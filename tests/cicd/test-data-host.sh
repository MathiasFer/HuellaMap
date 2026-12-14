#!/usr/bin/env bash
# Runs infrastructure/data-host/data-host.sh in a disposable machine (Docker in Docker) with a simulated SSM:
# first start, restart with the same data, and the allowed and refused connections. Needs about 5 GB of memory.
set -euo pipefail
export MSYS_NO_PATHCONV=1
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && { pwd -W 2>/dev/null || pwd; })"
NAME="hm-data-host-$$"
trap 'docker rm -f -v "$NAME" >/dev/null 2>&1 || :' EXIT
pass() { echo "PASS: $1"; }
fail() { echo "FAIL: $1"; exit 1; }
inside() { docker exec -i "$NAME" bash -euo pipefail "$@"; }

docker run -d --name "$NAME" --privileged -e DOCKER_TLS_CERTDIR= -v "$ROOT:/repo:ro" docker:27.5.1-dind >/dev/null
for _ in $(seq 1 60); do if docker exec "$NAME" docker info >/dev/null 2>&1; then break; fi; sleep 1; done
docker exec "$NAME" apk add --no-cache -q bash openssl curl coreutils util-linux
for image in $(sed -nE 's/^ +image: ([^$]+)$/\1/p' "$ROOT/infrastructure/data-host/compose.yaml"); do
  docker exec "$NAME" docker pull -q "$image" >/dev/null
done

inside <<'SETUP'
mkdir -p /opt/huellamap /data /ssm
mount -t tmpfs tmpfs /data
cd /opt/huellamap
cp /repo/infrastructure/data-host/{compose.yaml,nginx.conf,data-host.sh} .
cp /repo/automation/n8n/compose.yaml n8n.yaml
cat > host.env <<ENV
PROJECT=huellamap
ENVIRONMENT=qa
AWS_REGION=us-east-1
PRIVATE_IP=$(hostname -i)
DATA_DIR=/data
N8N_IMAGE=nginx:1.27.3-alpine@sha256:814a8e88df978ade80e584cc5b333144b9372a8e3c98872d07137dbf3b44d0e4
N8N_DB_HOST=database.invalid
N8N_DB_CA_SHA256=b1711d12bae51838581281e23b6cb97b1074016873b4dafc80ed14002462dd77
ENV
# Simulated SSM: one file per parameter. n8n itself is replaced by a small image; it has its own tests.
cat > /usr/local/bin/aws <<'AWS'
#!/usr/bin/env bash
operation="$2"
while (($#)); do case "$1" in --name) name="$2"; shift;; --value) value="$2"; shift;; --type) type="$2"; shift;; esac; shift; done
file="/ssm/${name//\//_}"
if [[ "$operation" == get-parameter ]]; then cat "$file" 2>/dev/null || exit 254
else [[ "$type" == SecureString ]]; cp "${value#file://}" "$file"; fi
AWS
chmod +x /usr/local/bin/aws
for name in data_elastic-password search_elasticsearch-password automation_N8N_ENCRYPTION_KEY automation_N8N_DB_PASSWORD; do
  openssl rand -hex 32 > "/ssm/_huellamap_qa_$name"
done
SETUP

inside -c 'bash /opt/huellamap/data-host.sh apply' || fail "first start"
pass "a new host starts"
inside -c 'bash /opt/huellamap/data-host.sh verify' || fail "connections"
inside -c 'echo kept | docker exec -i huellamap-kafka /opt/kafka/bin/kafka-console-producer.sh --bootstrap-server localhost:9092 --topic reports.events 2>/dev/null
  sha256sum /ssm/* > /tmp/before; docker rm -f $(docker ps -aq) >/dev/null; rm -rf /run/huellamap'
output="$(inside -c 'bash /opt/huellamap/data-host.sh apply')" || fail "restart"
if grep -qE '^(issued|published)' <<<"$output"; then fail "a restart changed certificates: $output"; fi
inside -c 'sha256sum -c --quiet /tmp/before
  docker exec huellamap-kafka /opt/kafka/bin/kafka-console-consumer.sh --bootstrap-server localhost:9092 --topic reports.events --from-beginning --max-messages 1 --timeout-ms 15000 2>/dev/null | grep -qx kept' || fail "data was lost"
pass "a restart keeps data, certificates and secrets"
if inside -c 'docker rm -f $(docker ps -aq) >/dev/null; umount -l /data; bash /opt/huellamap/data-host.sh apply' >/dev/null 2>&1; then fail "it wrote without the data volume"; fi
pass "it stops when the data volume is missing"
