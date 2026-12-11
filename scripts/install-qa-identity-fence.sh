#!/usr/bin/env bash
# Reserve legacy service ports before Docker whenever QA delegates them to ECS.
set -euo pipefail

install -d -m 0755 /usr/local/libexec /etc/systemd/system/docker.service.d
cat > /usr/local/libexec/huellamap-identity-fence <<'SH'
#!/usr/bin/env bash
set -euo pipefail
for service in identity reports; do
  target="$(timeout 15 aws ssm get-parameter --region us-east-1 \
    --name "/huellamap/qa/compute/activation/${service}-service" \
    --query Parameter.Value --output text 2>/dev/null)" || target=unknown
  if [[ "$target" == ec2 ]]; then
    systemctl stop "huellamap-${service}-fence.socket"
  else
    systemctl start "huellamap-${service}-fence.socket"
  fi
done
SH
chmod 0755 /usr/local/libexec/huellamap-identity-fence
cat > /etc/systemd/system/huellamap-identity-fence.socket <<'UNIT'
[Unit]
Description=HuellaMap QA legacy Identity port reservation

[Socket]
ListenStream=127.0.0.1:8081
Accept=yes
MaxConnections=4
UNIT
cat > /etc/systemd/system/huellamap-identity-fence@.service <<'UNIT'
[Unit]
Description=Reject connection to parked EC2 Identity

[Service]
StandardInput=socket
ExecStart=/usr/bin/false
DynamicUser=yes
NoNewPrivileges=yes
UNIT
sed -e 's/Identity/Reports/g' -e 's/:8081/:8082/' \
  /etc/systemd/system/huellamap-identity-fence.socket > /etc/systemd/system/huellamap-reports-fence.socket
sed 's/Identity/Reports/g' /etc/systemd/system/huellamap-identity-fence@.service \
  > /etc/systemd/system/huellamap-reports-fence@.service
cat > /etc/systemd/system/huellamap-identity-fence.service <<'UNIT'
[Unit]
Description=Read durable QA Identity compute activation
Wants=network-online.target
After=network-online.target
Before=docker.service

[Service]
Type=oneshot
ExecStart=/usr/local/libexec/huellamap-identity-fence
UNIT
cat > /etc/systemd/system/docker.service.d/huellamap-identity-fence.conf <<'UNIT'
[Unit]
Requires=huellamap-identity-fence.service
After=huellamap-identity-fence.service
UNIT
systemctl daemon-reload
