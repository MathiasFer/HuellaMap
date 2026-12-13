#!/usr/bin/env bash
# Install the dedicated QA TLS proxy on the data host. Run through SSM.
set -euo pipefail
umask 077
region=us-east-1
ip=10.10.10.10
[[ "$(aws sts get-caller-identity --region "$region" --query Account --output text)" == 485209667102 ]]
ip -4 addr show | grep -F "$ip/" >/dev/null
mountpoint -q /mnt/huellamap-data
exec 9>/run/lock/huellamap-n8n-proxy.lock
flock -w 20 9

if ! command -v nginx >/dev/null 2>&1; then
  dnf install -y nginx >/dev/null
fi

tls=/mnt/huellamap-data/n8n-tls
runtime=/etc/huellamap/n8n-proxy
install -d -m 700 "$tls" "$runtime"
work=$(mktemp -d "$tls/.build.XXXXXX")
trap 'rm -rf -- "$work"' EXIT

if [[ ! -s "$tls/ca.pem" && ! -s "$tls/ca.key" ]]; then
  openssl req -x509 -newkey rsa:3072 -nodes -sha256 -days 1825 \
    -subj '/CN=HuellaMap QA n8n private CA' \
    -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' \
    -addext 'keyUsage=critical,keyCertSign,cRLSign' \
    -keyout "$work/ca.key" -out "$work/ca.pem" 2>/dev/null
  install -m 600 "$work/ca.key" "$tls/ca.key"
  install -m 644 "$work/ca.pem" "$tls/ca.pem"
fi
[[ -s "$tls/ca.key" && -s "$tls/ca.pem" ]]
openssl x509 -in "$tls/ca.pem" -checkend 2592000 -noout >/dev/null

if [[ ! -s "$tls/server.pem" || ! -s "$tls/server.key" ]] ||
   ! openssl x509 -in "$tls/server.pem" -checkend 2592000 -noout >/dev/null ||
   ! openssl verify -CAfile "$tls/ca.pem" -verify_ip "$ip" "$tls/server.pem" >/dev/null; then
  openssl req -new -newkey rsa:2048 -nodes -subj "/CN=$ip" \
    -keyout "$work/server.key" -out "$work/server.csr" 2>/dev/null
  printf 'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=IP:%s\n' "$ip" >"$work/extensions"
  openssl x509 -req -sha256 -days 365 -in "$work/server.csr" \
    -CA "$tls/ca.pem" -CAkey "$tls/ca.key" -set_serial "0x$(openssl rand -hex 16)" \
    -extfile "$work/extensions" -out "$work/server.pem" 2>/dev/null
  install -m 600 "$work/server.key" "$tls/server.key"
  install -m 644 "$work/server.pem" "$tls/server.pem"
fi

cat >"$work/nginx.conf" <<NGINX
user nginx;
pid /run/huellamap-n8n-proxy.pid;
error_log /var/log/nginx/huellamap-n8n-proxy-error.log warn;
worker_processes 1;
events { worker_connections 128; }
http {
    include /etc/huellamap/search-tls/*.conf;
    access_log off;
    server_tokens off;
    client_max_body_size 256k;
    server {
        listen $ip:8443 ssl;
        ssl_protocols TLSv1.2 TLSv1.3;
        ssl_certificate $tls/server.pem;
        ssl_certificate_key $tls/server.key;
        location = /webhook/huellamap-report {
            limit_except POST { deny all; }
            proxy_set_header Host 127.0.0.1:5678;
            proxy_set_header X-Forwarded-Proto https;
            proxy_connect_timeout 5s;
            proxy_read_timeout 20s;
            proxy_pass http://127.0.0.1:5678;
        }
        location / { return 404; }
    }
}
NGINX
nginx -t -c "$work/nginx.conf"
install -m 600 "$work/nginx.conf" "$runtime/nginx.conf"
cat >"$work/proxy.service" <<UNIT
[Unit]
Description=HuellaMap QA private n8n webhook TLS proxy
After=network-online.target docker.service
Wants=network-online.target
RequiresMountsFor=$tls
[Service]
Type=simple
ExecStart=/usr/sbin/nginx -g 'daemon off;' -c $runtime/nginx.conf
ExecReload=/usr/sbin/nginx -s reload -c $runtime/nginx.conf
Restart=on-failure
[Install]
WantedBy=multi-user.target
UNIT
install -m 644 "$work/proxy.service" /etc/systemd/system/huellamap-n8n-proxy.service
systemctl daemon-reload
systemctl enable huellamap-n8n-proxy.service
if systemctl is-active --quiet huellamap-n8n-proxy.service; then
  systemctl reload huellamap-n8n-proxy.service
else
  systemctl start huellamap-n8n-proxy.service
fi
openssl verify -CAfile "$tls/ca.pem" -verify_ip "$ip" "$tls/server.pem"
openssl x509 -in "$tls/ca.pem" -noout -fingerprint -sha256

# Publish only the CA certificate. A different existing CA requires explicit rotation.
ca_parameter=/huellamap/qa/automation/N8N_WEBHOOK_CA_PEM
parameter_args=(--region us-east-1 --name "$ca_parameter")
if aws ssm get-parameter "${parameter_args[@]}" --query Parameter.Value --output text >"$work/published-ca.pem" 2>"$work/ssm.err"; then
  [[ "$(openssl x509 -in "$work/published-ca.pem" -noout -fingerprint -sha256)" == \
     "$(openssl x509 -in "$tls/ca.pem" -noout -fingerprint -sha256)" ]] || {
    echo 'Published CA does not match the persistent CA' >&2
    exit 1
  }
elif grep -q '(ParameterNotFound)' "$work/ssm.err"; then
  aws ssm put-parameter "${parameter_args[@]}" --type String --value "file://$tls/ca.pem" >/dev/null
else
  echo 'Unable to verify the published CA in SSM' >&2
  exit 1
fi
