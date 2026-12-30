#!/usr/bin/env bash
# RabbitMQ, MongoDB, MQTT (HM-70) and the temporary S3 credentials of the data host (HM-68), with a simulated SSM and STS, and the way in
# which a task reaches them (modules/service-ecs). It leaves out Kafka, Elasticsearch and n8n, which test-data-host.sh
# starts, so it needs about 1.5 GB of memory.
set -euo pipefail
export MSYS_NO_PATHCONV=1
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && { pwd -W 2>/dev/null || pwd; })"
NAME="hm-messaging-$$"
PYTHON="$(sed -nE 's/.*"(docker\.io\/library\/python@sha256:[a-f0-9]{64})".*/\1/p' "$ROOT/infrastructure/terraform/stacks/clean-platform/database.tf" | head -1)"
MODULE="$ROOT/infrastructure/terraform/modules/service-ecs"
cleanup() { docker rm -f -v "$NAME-sidecar" "$NAME" >/dev/null 2>&1 || :; docker network rm "$NAME" >/dev/null 2>&1 || :; }
trap '[[ -n "${KEEP:-}" ]] || cleanup' EXIT
pass() { echo "PASS: $1"; }
fail() { echo "FAIL: $1"; exit 1; }
inside() { docker exec -i "$NAME" bash -euo pipefail "$@"; }

docker network create "$NAME" >/dev/null
docker run -d --name "$NAME" --network "$NAME" --privileged -e DOCKER_TLS_CERTDIR= -v "$ROOT:/repo:ro" docker:27.5.1-dind >/dev/null
for _ in $(seq 1 60); do if docker exec "$NAME" docker info >/dev/null 2>&1; then break; fi; sleep 1; done
docker exec "$NAME" apk add --no-cache -q bash openssl curl coreutils util-linux python3 >/dev/null
inside <<'SETUP'
mkdir -p /opt/huellamap /data /ssm
mount -t tmpfs tmpfs /data
cd /opt/huellamap
cp /repo/infrastructure/data-host/* /repo/infrastructure/rabbitmq/topology.py .
cp /repo/automation/n8n/compose.yaml n8n.yaml
echo unused > rds-ca.pem
cat > host.env <<ENV
PROJECT=huellamap
ENVIRONMENT=qa
AWS_REGION=us-east-1
PRIVATE_IP=$(hostname -i)
DATA_DIR=/data
N8N_IMAGE=unused
N8N_DB_HOST=unused
N8N_DB_CA_SHA256=$(sha256sum < rds-ca.pem | cut -d' ' -f1)
MESSAGING=1
HEARTBEAT_LIMIT_SECONDS=8
STORAGE_BUCKET=photos
STORAGE_ROLE_ARN=arn:aws:iam::111111111111:role/LabRole
ENV
# One file per SSM parameter. STS keeps the policy that it receives.
cat > /usr/local/bin/aws <<'AWS'
#!/usr/bin/env bash
operation="$2"
while (($#)); do case "$1" in --name) name="$2"; shift;; --value) value="$2"; shift;; --type) type="$2"; shift;; --policy) policy="$2"; shift;; --role-session-name) session="$2"; shift;; esac; shift; done
if [[ "$operation" == assume-role ]]; then
  printf '%s' "$policy" > "/ssm/policy-$session"
  printf '{"AccessKeyId":"AKIA-%s","SecretAccessKey":"simulated","Token":"simulated","Expiration":"2099-01-01T00:00:00+00:00"}' "$session"
  exit
fi
file="/ssm/${name//\//_}"
if [[ "$operation" == get-parameter ]]; then cat "$file" 2>/dev/null || exit 254
else [[ "$type" == SecureString ]]; cp "${value#file://}" "$file"; fi
AWS
chmod +x /usr/local/bin/aws
for name in data_elastic-password automation_N8N_ENCRYPTION_KEY automation_N8N_DB_PASSWORD; do openssl rand -hex 32 > "/ssm/_huellamap_qa_$name"; done
# The same functions, without the services that this test leaves out.
sed '/^case "\${1:-}" in/,$d' data-host.sh > functions.sh
cat > messaging-only.sh <<'RUN'
. /opt/huellamap/functions.sh
environment_file
mkdir -p "$TLS"
[[ -s "$TLS/ca.key" ]] || openssl req -x509 -newkey rsa:3072 -nodes -sha256 -days 30 -subj "/CN=test CA" -addext 'keyUsage=critical,keyCertSign,cRLSign' -keyout "$TLS/ca.key" -out "$TLS/ca.pem" 2>/dev/null
issue proxy n8n-proxy "extendedKeyUsage=serverAuth
subjectAltName=IP:$PRIVATE_IP"
for name in "${CLIENTS[@]}"; do issue "clients/$name" "huellamap-qa-$name" "extendedKeyUsage=clientAuth"; done
messaging_files
compose up --detach --quiet-pull --wait --wait-timeout 300 rabbitmq mongodb mqtt mqtt-monitor proxy
messaging
RUN
SETUP

inside -c 'bash /opt/huellamap/messaging-only.sh >/tmp/log 2>&1 || { cat /tmp/log; docker logs --tail 30 huellamap-mqtt; docker inspect -f "{{json .State}} {{json .HostConfig.Ulimits}}" huellamap-mqtt; docker exec huellamap-mqtt sh -c "id; ulimit -n; cat /etc/hosts; ls -ln /tls /access"; docker logs --tail 30 huellamap-rabbitmq; docker logs --tail 5 huellamap-mongodb; docker logs --tail 5 huellamap-proxy; exit 1; }' || fail "first start"
pass "RabbitMQ, MongoDB and the credentials start"
inside -c '. /opt/huellamap/functions.sh; verify_messaging' || fail "connections"

inside -c 'for file in /ssm/policy-*; do python3 -m json.tool "$file" >/dev/null; [[ $(wc -c < "$file") -le 2048 ]]; done
  grep -q "\"Action\":\[\"s3:PutObject\"\],\"Resource\":\[\"arn:aws:s3:::photos/raw-posts/\*\"\]" /ssm/policy-huellamap-qa-scraper
  ! grep -q "raw-posts\|report" /ssm/policy-huellamap-qa-organization
  ! grep -q "Put\|Delete" /ssm/policy-huellamap-qa-enrichment' || fail "storage policies"
pass "each session only has the files and actions of its service"

inside -c '. /opt/huellamap/functions.sh
  state() { mqtt_client scraper mosquitto_pub -r -t "qa/scraper/telemetry/$1" -m "$2"; }
  logged() { for _ in $(seq 1 30); do if docker logs huellamap-mqtt-monitor 2>&1 | grep -q "$1"; then return; fi; sleep 1; done; docker logs huellamap-mqtt-monitor; echo "missing: $1"; exit 1; }
  sleep 10; ! docker logs huellamap-mqtt-monitor 2>&1 | grep ALERT
  state run "{\"type\":\"STARTED\"}"; logged "SCRAPER_RUN {\"type\":\"STARTED\"}"; logged SCRAPER_HEARTBEAT_ALERT
  state heartbeat "{\"type\":\"HEARTBEAT\"}"; logged SCRAPER_HEARTBEAT_RECOVERED
  state run "{\"type\":\"FINISHED\"}"; logged FINISHED; sleep 10
  [[ $(docker logs huellamap-mqtt-monitor 2>&1 | grep -c ALERT) == 1 && "$(docker exec huellamap-mqtt-monitor cat /tmp/run)" == *FINISHED* ]]
  [[ "$(mqtt_client monitor mosquitto_sub -W 4 -t "qa/#")" == *FINISHED* && "$(mqtt_client scraper mosquitto_sub -W 4 -t "qa/#")" != *type* ]]
  ! docker inspect huellamap-mqtt-monitor huellamap-mqtt | grep -q "$(stored mqtt-monitor)"' || fail "telemetry"
pass "the monitor shows the state, warns about missing heartbeats only during a run, and recovers"

inside -c 'sha256sum /ssm/_* /data/passwords/* > /tmp/before
  docker exec huellamap-rabbitmq rabbitmqctl -q eval "rabbit_basic:publish(rabbit_misc:r(<<\"/\">>, exchange, <<\"qa.work\">>), <<\"post.collected\">>, #{delivery_mode => 2}, <<\"kept\">>)." >/dev/null 2>&1 || :
  docker rm -f huellamap-mqtt-monitor huellamap-mqtt huellamap-rabbitmq huellamap-mongodb huellamap-proxy >/dev/null; rm -rf /run/huellamap
  bash /opt/huellamap/messaging-only.sh > /tmp/again 2>&1 || { cat /tmp/again; exit 1; }
  ! grep -E "^(issued|published)" /tmp/again
  sha256sum -c --quiet /tmp/before
  . /opt/huellamap/functions.sh; verify_messaging >/dev/null' || fail "restart"
pass "a new host with the same volume keeps users, passwords and certificates"

# A task: the sidecar and a service in the same network namespace, as in Fargate.
IP="$(inside -c 'hostname -i')"
parameter() { inside -c "cat /ssm/_huellamap_qa_$1 2>/dev/null || cat /data/tls/$2"; }
CA="$(inside -c 'cat /data/tls/ca.pem')"
docker run -d --name "$NAME-sidecar" --network "$NAME" -e "STORAGE_URL=https://$IP:8443/storage-credentials" -e "STORAGE_CA=$CA" \
  -e "STORAGE_CERTIFICATE=$(inside -c 'cat /data/tls/clients/enrichment/server.pem')" -e "STORAGE_KEY=$(inside -c 'cat /data/tls/clients/enrichment/server.key')" \
  --entrypoint python "$PYTHON" -c "$(tr -d '\r' < "$MODULE/storage-credentials.py")" >/dev/null
task() { docker run --rm --network "container:$NAME-sidecar" --user 10001 --entrypoint /bin/sh "$@"; }
script="$(tr -d '\r' < "$MODULE/launch.sh")"
output="$(task -e "DATA_CA=$CA" -e SOURCE_SESSION='{"private":1}' "$PYTHON" -c "$script" launch python -c "
import json, os, ssl, time, urllib.request
for _ in range(20):
    try:
        found = json.load(urllib.request.urlopen('http://127.0.0.1:9100/')); break
    except OSError: time.sleep(1)
assert found['AccessKeyId'] == 'AKIA-huellamap-qa-enrichment' and found['Expiration'].endswith('Z'), 'credentials'
assert 'DATA_CA' not in os.environ and 'SOURCE_SESSION' not in os.environ, 'environment'
assert oct(os.stat('/tmp/cookies.json').st_mode)[-3:] == '600', 'mode'
import socket
for port in (5671, 27017):
    with ssl.create_default_context().wrap_socket(socket.create_connection(('$IP', port)), server_hostname='$IP'): pass
print('ready')")" || fail "task: $output"
[[ "$output" == ready ]] || fail "task: $output"
pass "a task gets its credentials and trusts the data host, and its files are private"
if task -e DATABASE_URL=postgresql://user@host/db?sslmode=require "$PYTHON" -c "$script" launch true 2>/dev/null; then fail "a database without verification was accepted"; fi
pass "a database address without verification is refused"
[[ "$(docker inspect -f '{{json .NetworkSettings.Ports}}' "$NAME-sidecar")" == "{}" ]] || fail "the sidecar publishes a port"
if docker run --rm --network "$NAME" "$PYTHON" python -c "import urllib.request; urllib.request.urlopen('http://$NAME-sidecar:9100/', timeout=3)" 2>/dev/null; then fail "another task can read the credentials"; fi
pass "another task cannot read the credentials"
