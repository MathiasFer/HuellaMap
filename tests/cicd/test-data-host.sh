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

N8N_IMAGE="$(sed -nE 's/.*"(n8nio\/n8n:[^"]+@sha256:[a-f0-9]{64})".*/\1/p' "$ROOT/infrastructure/terraform/stacks/clean-platform/data-host.tf")"
DB_IMAGE="$(sed -nE 's/.*"(docker\.io\/postgis\/postgis@sha256:[a-f0-9]{64})".*/\1/p' "$ROOT/infrastructure/terraform/stacks/clean-platform/database.tf")"
docker exec -i -e "N8N_IMAGE=$N8N_IMAGE" -e "DB_IMAGE=$DB_IMAGE" "$NAME" bash -euo pipefail <<'SETUP'
mkdir -p /opt/huellamap /data /ssm
mount -t tmpfs tmpfs /data
cd /opt/huellamap
cp /repo/infrastructure/data-host/{compose.yaml,nginx.conf,data-host.sh} .
cp /repo/automation/n8n/compose.yaml n8n.yaml
cp /repo/automation/n8n/huellamap-report-webhook.json workflow.json
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=database -addext "subjectAltName=IP:$(hostname -i),DNS:localhost" -keyout db.key -out rds-ca.pem 2>/dev/null
cat > host.env <<ENV
PROJECT=huellamap
ENVIRONMENT=qa
AWS_REGION=us-east-1
PRIVATE_IP=$(hostname -i)
DATA_DIR=/data
N8N_IMAGE=$N8N_IMAGE
N8N_DB_CA_SHA256=$(sha256sum < rds-ca.pem | cut -d' ' -f1)
ENV
# Simulated SSM: one file per parameter.
cat > /usr/local/bin/aws <<'AWS'
#!/usr/bin/env bash
operation="$2"
while (($#)); do case "$1" in --name) name="$2"; shift;; --value) value="$2"; shift;; --type) type="$2"; shift;; esac; shift; done
file="/ssm/${name//\//_}"
if [[ "$operation" == get-parameter ]]; then cat "$file" 2>/dev/null || exit 254
else [[ "$type" == SecureString ]]; cp "${value#file://}" "$file"; fi
AWS
chmod +x /usr/local/bin/aws
for name in data_elastic-password search_elasticsearch-password automation_N8N_ENCRYPTION_KEY automation_N8N_DB_PASSWORD automation_N8N_AUTOMATION_DB_PASSWORD automation_N8N_WEBHOOK_SECRET; do
  openssl rand -hex 32 > "/ssm/_huellamap_qa_$name"
done

# PostgreSQL with TLS in place of RDS, prepared by the real database bootstrap. Node checks the name localhost when the host is an address.
docker run -d --name database -p 5432:5432 -e POSTGRES_PASSWORD=local-only -v /opt/huellamap:/tls:ro -v /repo:/repo:ro "$DB_IMAGE" >/dev/null
for _ in $(seq 1 60); do if docker logs database 2>&1 | grep -q 'init process complete' && docker exec database pg_isready -q -h 127.0.0.1 -U postgres; then break; fi; sleep 1; done
docker exec -e "HOST=$(hostname -i)" -e "N8N=$(cat /ssm/_huellamap_qa_automation_N8N_DB_PASSWORD)" -e "WORKFLOW=$(cat /ssm/_huellamap_qa_automation_N8N_AUTOMATION_DB_PASSWORD)" database bash -euo pipefail -c '
  cp /tls/db.key /tls/rds-ca.pem "$PGDATA"; chown postgres "$PGDATA/db.key" "$PGDATA/rds-ca.pem"; chmod 600 "$PGDATA/db.key"
  psql -qU postgres -c "ALTER SYSTEM SET ssl_cert_file = \$\$rds-ca.pem\$\$" -c "ALTER SYSTEM SET ssl_key_file = \$\$db.key\$\$" -c "ALTER SYSTEM SET ssl = on" -c "SELECT pg_reload_conf()" \
    -c "ALTER DATABASE template_postgis IS_TEMPLATE false" -c "DROP DATABASE template_postgis" >/dev/null
  mkdir -p /work; export WORK=/work PGHOST="$HOST" PGSSLMODE=verify-full PGSSLROOTCERT=/tls/rds-ca.pem PGUSER=postgres PGPASSWORD=local-only
  for role in KEYCLOAK REPORTS SEARCH ANALYTICS; do export "PASSWORD_$role=unused"; done
  export PASSWORD_N8N="$N8N" PASSWORD_AUTOMATION_WORKFLOW="$WORKFLOW"
  AUTOMATION_SCHEMA="$(gzip -c /repo/automation/n8n/db/automation-schema.sql | base64 -w0)" bash /repo/infrastructure/database-bootstrap/bootstrap.sh'
SETUP

# It starts before the databases are verified: Kafka and Elasticsearch work, and nothing touches the database.
inside -c 'echo pending > /ssm/_huellamap_qa_data_database-host
  docker exec database psql -qAtU postgres n8n -c "SELECT count(*) FROM information_schema.tables WHERE table_schema = \$\$public\$\$" > /tmp/tables
  (bash /opt/huellamap/data-host.sh apply > /tmp/first.log 2>&1; echo $? > /tmp/first.exit) &
  for _ in $(seq 1 120); do if [[ "$(docker images -q n8nio/n8n)" ]] && docker ps -q --filter name=huellamap-elasticsearch --filter health=healthy | grep -q .; then break; fi; sleep 3; done
  sleep 15
  test ! -e /tmp/first.exit; test -z "$(docker ps -aq --filter name=huellamap-n8n)"; test ! -e /ssm/_huellamap_qa_data_host-ready
  docker exec database psql -qAtU postgres n8n -c "SELECT count(*) FROM information_schema.tables WHERE table_schema = \$\$public\$\$" | cmp - /tmp/tables
  printf "%s\n" "$(hostname -i)" > /ssm/_huellamap_qa_data_database-host
  for _ in $(seq 1 200); do if [[ -e /tmp/first.exit ]]; then break; fi; sleep 2; done
  cat /tmp/first.log; grep -qx 0 /tmp/first.exit' || fail "first start"
pass "n8n waits for the verified databases"
pass "a new host starts"
inside -c 'bash /opt/huellamap/data-host.sh verify' || fail "connections"
inside -c 'echo kept | docker exec -i huellamap-kafka /opt/kafka/bin/kafka-console-producer.sh --bootstrap-server localhost:9092 --topic reports.events 2>/dev/null
  sha256sum /ssm/* > /tmp/before; docker rm -f $(docker ps -aq --filter label=com.docker.compose.project=huellamap-data) >/dev/null; rm -rf /run/huellamap'
output="$(inside -c 'bash /opt/huellamap/data-host.sh apply')" || fail "restart"
if grep -qE '^(issued|published|imported)' <<<"$output"; then fail "a restart changed certificates: $output"; fi
inside -c 'sha256sum -c --quiet /tmp/before
  docker exec huellamap-kafka /opt/kafka/bin/kafka-console-consumer.sh --bootstrap-server localhost:9092 --topic reports.events --from-beginning --max-messages 1 --timeout-ms 15000 2>/dev/null | grep -qx kept' || fail "data was lost"
inside -c 'test -s /ssm/_huellamap_qa_data_host-ready' || fail "the host did not say that it is ready"
pass "a restart keeps data, certificates and secrets"
if inside -c 'docker rm -f $(docker ps -aq --filter label=com.docker.compose.project=huellamap-data) >/dev/null; umount -l /data; bash /opt/huellamap/data-host.sh apply' >/dev/null 2>&1; then fail "it wrote without the data volume"; fi
pass "it stops when the data volume is missing"
