#!/usr/bin/env bash
# Runs infrastructure/database-bootstrap/bootstrap.sh against disposable, offline PostgreSQL 16 servers with TLS
# and an administrator that, as on RDS, is not a superuser.
set -euo pipefail
export MSYS_NO_PATHCONV=1
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && { pwd -W 2>/dev/null || pwd; })"
IMAGE="$(sed -nE 's/.*"(docker\.io\/postgis\/postgis@sha256:[a-f0-9]{64})".*/\1/p' "$ROOT/infrastructure/terraform/stacks/clean-platform/database.tf")"
NAME="hm-database-bootstrap-$$"
trap 'docker rm -f "$NAME-a" "$NAME-b" >/dev/null 2>&1 || :' EXIT
pass() { echo "PASS: $1"; }
fail() { echo "FAIL: $1"; exit 1; }

start() {
  docker run -d --name "$1" --network none --tmpfs /var/lib/postgresql/data -e POSTGRES_PASSWORD=local-only \
    -v "$ROOT/infrastructure/database-bootstrap:/bootstrap:ro" -v "$ROOT/automation/n8n/db:/n8n:ro" "$IMAGE" >/dev/null
  for _ in $(seq 1 60); do
    if docker logs "$1" 2>&1 | grep -q 'init process complete' && docker exec "$1" pg_isready -q -h 127.0.0.1 -U postgres; then break; fi
    sleep 1
  done
  docker exec -i "$1" bash -euo pipefail <<'SETUP'
mkdir /work; cd /work
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=localhost -addext subjectAltName=DNS:localhost -keyout server.key -out rds.pem 2>/dev/null
cp server.key rds.pem "$PGDATA"; chown postgres "$PGDATA/server.key" "$PGDATA/rds.pem"; chmod 600 "$PGDATA/server.key"
echo "trusted = true" >> "$(pg_config --sharedir)/extension/postgis.control"   # RDS lets its administrator create it
psql -qU postgres -c "ALTER SYSTEM SET ssl_cert_file = 'rds.pem'" -c "ALTER SYSTEM SET ssl = on" -c "SELECT pg_reload_conf()" \
  -c "CREATE ROLE huellamap_db_admin LOGIN CREATEDB CREATEROLE PASSWORD 'admin-only'" \
  -c "ALTER DATABASE template_postgis IS_TEMPLATE false" -c "DROP DATABASE template_postgis" \
  -c "ALTER DATABASE postgres OWNER TO huellamap_db_admin" -c "ALTER DATABASE template1 OWNER TO huellamap_db_admin" >/dev/null
SETUP
}
# bootstrap <container> [password suffix]
bootstrap() {
  docker exec -i -e SUFFIX="${2:-1}" "$1" bash -euo pipefail <<'RUN'
export PGHOST=localhost PGSSLMODE=verify-full PGSSLROOTCERT=/work/rds.pem PGUSER=huellamap_db_admin PGPASSWORD=admin-only
for role in KEYCLOAK REPORTS SEARCH ANALYTICS N8N AUTOMATION_WORKFLOW; do export "PASSWORD_$role=secret-$role-$SUFFIX"; done
AUTOMATION_SCHEMA="$(gzip -c /n8n/automation-schema.sql | base64 -w0)" bash /bootstrap/bootstrap.sh
RUN
}
sql() { docker exec "$1" psql -XqAt -U postgres -d "$2" -v ON_ERROR_STOP=1 -c "$3"; }

start "$NAME-a"
bootstrap "$NAME-a" || fail "bootstrap of a new server"
pass "a new server gets isolated databases"
bootstrap "$NAME-a" 2 || fail "repeated bootstrap"
pass "repeating it applies the current passwords"
if docker logs "$NAME-a" 2>&1 | grep -q 'secret-'; then fail "a password reached the server log"; fi
pass "no password reaches the server log"

sql "$NAME-a" keycloak "SET ROLE keycloak; CREATE TABLE realm (id text PRIMARY KEY); INSERT INTO realm VALUES ('huellamap')"
sql "$NAME-a" reports "SET ROLE reports; CREATE TABLE report (id int, place geography(Point, 4326)); INSERT INTO report VALUES (1, 'POINT(-78.5 -0.2)')"
sql "$NAME-a" n8n "INSERT INTO automation.event_receipt (event_id, aggregate_id, event_type, schema_version, occurred_at, status) VALUES (gen_random_uuid(), gen_random_uuid(), 'x', 1, now(), 'COMPLETED')"
start "$NAME-b"
for db in keycloak reports n8n; do
  # Same administrator as the backup task.
  docker exec -e PGPASSWORD=admin-only "$NAME-a" pg_dump -h 127.0.0.1 -U huellamap_db_admin -Fc "$db" | docker exec -i "$NAME-b" bash -c "cat > /work/$db.dump; cp /work/$db.dump /work/$db.copy"
done
bootstrap "$NAME-b" || fail "restore"
pass "dumps are restored into an empty server"
[[ "$(sql "$NAME-b" keycloak "SELECT tableowner || ':' || (SELECT id FROM realm) FROM pg_tables WHERE tablename = 'realm'")" == keycloak:huellamap ]] || fail "keycloak data or owner"
[[ "$(sql "$NAME-b" reports "SELECT tableowner || ':' || (SELECT ST_AsText(place) FROM report) FROM pg_tables WHERE tablename = 'report'")" == 'reports:POINT(-78.5 -0.2)' ]] || fail "reports data or owner"
[[ "$(sql "$NAME-b" n8n "SELECT tableowner || ':' || (SELECT count(*) FROM automation.event_receipt) FROM pg_tables WHERE tablename = 'event_receipt'")" == automation_owner:1 ]] || fail "n8n data or owner"
pass "data and owners match"
docker exec "$NAME-b" cp /work/keycloak.copy /work/keycloak.dump
output="$(bootstrap "$NAME-b")" && grep -q 'keycloak: already restored' <<<"$output" || fail "repeating the same restore"
[[ "$(sql "$NAME-b" keycloak 'SELECT count(*) FROM realm')" == 1 ]] || fail "data changed when the restore was repeated"
pass "an interrupted restore can be repeated"
docker exec "$NAME-a" pg_dump -U postgres -Fc -Z1 keycloak | docker exec -i "$NAME-b" bash -c "cat > /work/keycloak.dump"
if bootstrap "$NAME-b" >/dev/null 2>&1; then fail "a second restore overwrote data"; fi
[[ "$(sql "$NAME-b" keycloak 'SELECT count(*) FROM realm')" == 1 ]] || fail "data changed after the refused restore"
pass "a database with tables is never overwritten"
