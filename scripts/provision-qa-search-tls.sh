#!/usr/bin/env bash
# Add private Search TLS to the existing QA Nginx listener configuration.
set -euo pipefail
umask 077
ip=10.10.10.10
port=9201
[[ "$(aws sts get-caller-identity --region us-east-1 --query Account --output text)" == 485209667102 ]]
ip -4 addr show | grep -F "$ip/" >/dev/null
mountpoint -q /mnt/huellamap-data
systemctl is-active --quiet huellamap-n8n-proxy.service
exec 9>/run/lock/huellamap-n8n-proxy.lock
flock -w 20 9
tls=/mnt/huellamap-data/search-tls
include=/etc/huellamap/search-tls
config=/etc/huellamap/n8n-proxy/nginx.conf
install -d -m 700 "$tls" "$include"
work="$(mktemp -d "$tls/.build.XXXXXX")"
trap 'rm -rf -- "$work"' EXIT
if [[ ! -e "$tls/ca.pem" && ! -e "$tls/ca.key" ]]; then
    openssl req -x509 -newkey rsa:3072 -nodes -sha256 -days 1825 \
        -subj '/CN=HuellaMap QA Search CA' \
        -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' \
        -addext 'keyUsage=critical,keyCertSign,cRLSign' \
        -keyout "$work/ca.key" -out "$work/ca.pem" 2>/dev/null
    install -m 600 "$work/ca.key" "$tls/ca.key"
    install -m 644 "$work/ca.pem" "$tls/ca.pem"
fi
[[ -s "$tls/ca.pem" && -s "$tls/ca.key" ]]
openssl x509 -in "$tls/ca.pem" -checkend 2592000 -noout >/dev/null
if [[ ! -s "$tls/server.pem" || ! -s "$tls/server.key" ]] ||
   ! openssl x509 -in "$tls/server.pem" -checkend 2592000 -noout >/dev/null; then
    openssl req -new -newkey rsa:2048 -nodes -subj "/CN=$ip" \
        -keyout "$work/server.key" -out "$work/server.csr" 2>/dev/null
    printf 'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=IP:%s\n' "$ip" >"$work/extensions"
    openssl x509 -req -sha256 -days 365 -in "$work/server.csr" -CA "$tls/ca.pem" -CAkey "$tls/ca.key" \
        -set_serial "0x$(openssl rand -hex 16)" -extfile "$work/extensions" -out "$work/server.pem" 2>/dev/null
    install -m 600 "$work/server.key" "$tls/server.key"
    install -m 644 "$work/server.pem" "$tls/server.pem"
fi
openssl verify -CAfile "$tls/ca.pem" -verify_ip "$ip" "$tls/server.pem" >/dev/null
cat >"$work/search.conf" <<NGINX
server {
    listen $ip:$port ssl;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_certificate $tls/server.pem;
    ssl_certificate_key $tls/server.key;
    client_max_body_size 10m;
    location / {
        proxy_set_header Host 127.0.0.1:9200;
        proxy_connect_timeout 3s;
        proxy_read_timeout 30s;
        proxy_pass http://127.0.0.1:9200;
    }
}
NGINX
[[ -f "$config" ]]
cp -p "$config" "$work/baseline.conf"
if [[ -f "$include/search.conf" ]]; then cp -p "$include/search.conf" "$work/baseline-search.conf"; fi
install -m 600 "$work/search.conf" "$include/search.conf"
if ! grep -Fq "include $include/*.conf;" "$config"; then
    [[ "$(grep -c '^http {$' "$config")" == 1 ]]
    sed "/^http {$/a\\    include $include/*.conf;" "$work/baseline.conf" >"$work/with-search.conf"
    install -m 600 "$work/with-search.conf" "$config"
fi
restore_proxy() {
    install -m 600 "$work/baseline.conf" "$config"
    if [[ -f "$work/baseline-search.conf" ]]; then
        install -m 600 "$work/baseline-search.conf" "$include/search.conf"
    else
        rm -f -- "$include/search.conf"
    fi
    systemctl reload huellamap-n8n-proxy.service
}
if ! nginx -t -c "$config" || ! systemctl reload huellamap-n8n-proxy.service; then
    restore_proxy
    exit 1
fi
status="$(curl --noproxy '*' --cacert "$tls/ca.pem" --silent --show-error --max-time 10 \
    --output /dev/null --write-out '%{http_code}' "https://$ip:$port/" || true)"
if [[ "$status" != 401 ]]; then
    restore_proxy
    echo 'Expected authenticated Elasticsearch endpoint was not reachable' >&2
    exit 1
fi
if curl --noproxy '*' --silent --max-time 5 --output /dev/null "https://$ip:$port/"; then
    restore_proxy
    echo 'Untrusted Elasticsearch certificate was unexpectedly accepted' >&2
    exit 1
fi
systemctl is-active --quiet huellamap-n8n-proxy.service
python3 - "$tls/ca.pem" <<'PY'
import base64
from pathlib import Path
import ssl
import sys
import urllib.error
import urllib.request
from importlib.util import module_from_spec, spec_from_file_location
import json
import tempfile

spec = spec_from_file_location("qa_rds", Path.cwd() / "provision-rds-databases.py")
rds = module_from_spec(spec)
spec.loader.exec_module(rds)
config = Path("/opt/huellamap/.env")
password = next(line.partition("=")[2].strip().strip("\"'") for line in config.read_text().splitlines()
                if line.startswith("ELASTIC_PASSWORD="))
user = "huellamap_qa_projection_search"
role = user
ca = Path(sys.argv[1])
root = "https://10.10.10.10:9201"
client = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                    urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(ca))))

def request(method, path, login=None, secret=None, body=None):
    headers = {"Content-Type": "application/json"}
    if login is not None:
        encoded = base64.b64encode(f"{login}:{secret}".encode()).decode()
        headers["Authorization"] = "Basic " + encoded
    req = urllib.request.Request(root + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers=headers, method=method)
    try:
        with client.open(req, timeout=10) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        return error.code, {}

with tempfile.TemporaryDirectory(prefix="hm37-es-") as scratch:
    directory = Path(scratch)
    parameter = "/huellamap/qa/search/elasticsearch-password"
    existing = request("GET", f"/_security/user/{user}", "elastic", password)[0]
    metadata = rds.aws("ssm", "describe-parameters", "--parameter-filters",
                       f"Key=Name,Option=Equals,Values={parameter}")["Parameters"]
    if existing not in (200, 404) or (existing == 200 and not metadata):
        raise SystemExit("Search credential requires explicit reconciliation")
    secret = rds.parameter(directory, parameter)
    grant = {"cluster": ["monitor"], "indices": [
        {"names": ["huellamap-qa-search-reports", "huellamap-qa-search-reports-v*"],
         "privileges": ["read", "write", "manage"]}]}
    if request("PUT", f"/_security/role/{role}", "elastic", password, grant)[0] != 200:
        raise SystemExit("Unable to configure scoped Search role")
    if existing == 404:
        if request("PUT", f"/_security/user/{user}", "elastic", password,
                   {"password": secret, "roles": [role]})[0] != 200:
            raise SystemExit("Unable to create Search account")
    user_status, identity = request("GET", "/_security/_authenticate", user, secret)
    if user_status != 200 or identity.get("roles") != [role]:
        raise SystemExit("Search account did not authenticate with the expected role")
    if request("HEAD", "/hm37-outside-search-scope", user, secret)[0] != 403:
        raise SystemExit("Search account namespace isolation was not verified")
    ca_parameter = "/huellamap/qa/search/elasticsearch-ca-pem"
    value = ca.read_text()
    ca_metadata = rds.aws("ssm", "describe-parameters", "--parameter-filters",
                          f"Key=Name,Option=Equals,Values={ca_parameter}")["Parameters"]
    if not ca_metadata:
        payload = directory / "ca.json"
        payload.write_text(json.dumps({"Name": ca_parameter, "Type": "String", "Value": value}))
        rds.aws("ssm", "put-parameter", "--cli-input-json", f"file://{payload}")
    elif rds.aws("ssm", "get-parameter", "--name", ca_parameter)["Parameter"]["Value"] != value:
        raise SystemExit("Existing Search CA differs; no rotation performed")
    print("Private TLS, required authentication and scoped Search account verified.")
PY
