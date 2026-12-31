#!/usr/bin/env bash
# Runs infrastructure/database-bootstrap/bootstrap.sh against disposable, offline PostgreSQL 16 servers with TLS
# and an administrator that, as on RDS, is not a superuser.
set -euo pipefail
export MSYS_NO_PATHCONV=1
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && { pwd -W 2>/dev/null || pwd; })"
IMAGE="$(sed -nE 's/.*"(docker\.io\/postgis\/postgis@sha256:[a-f0-9]{64})".*/\1/p' "$ROOT/infrastructure/terraform/stacks/clean-platform/database.tf")"
NAME="hm-database-bootstrap-$$"
SCRATCH="$(cd "$(mktemp -d)" && { pwd -W 2>/dev/null || pwd; })"
trap 'docker rm -f "$NAME-a" "$NAME-b" >/dev/null 2>&1 || :; rm -rf "$SCRATCH"' EXIT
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
# bootstrap <container> [password suffix] [split Search roles] [more databases]
bootstrap() {
  docker exec -i -e SEARCH_ROLE_ISOLATION="${3:-0}" -e SUFFIX="${2:-1}" -e EXTRA_DATABASES="${4:-}" "$1" bash -euo pipefail <<'RUN'
export PGHOST=localhost PGSSLMODE=verify-full PGSSLROOTCERT=/work/rds.pem PGUSER=huellamap_db_admin PGPASSWORD=admin-only
for role in KEYCLOAK REPORTS SEARCH SEARCH_RUNTIME SEARCH_MIGRATOR ANALYTICS N8N AUTOMATION_WORKFLOW MAP ORGANIZATIONS SCRAPER; do export "PASSWORD_$role=secret-$role-$SUFFIX"; done
AUTOMATION_SCHEMA="$(gzip -c /n8n/automation-schema.sql | base64 -w0)" bash /bootstrap/bootstrap.sh
RUN
}
# backup <container> <databases> <0|1>: the script of the backup task, with the administrator of the task
backup() {
  docker exec -e DATABASES="$2" -e DUMP="$3" -e QUIET="${4:-0}" -e QUIET_TRIES=1 -e PGHOST=localhost -e PGSSLMODE=verify-full -e PGSSLROOTCERT=/work/rds.pem \
    -e PGUSER=huellamap_db_admin -e PGPASSWORD=admin-only "$1" bash /bootstrap/backup.sh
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
backup "$NAME-a" "keycloak reports search analytics n8n" 1 || fail "backup"
docker exec "$NAME-a" cat /work/backup.tar > "$SCRATCH/backup.tar"
# A service that is still connected, as Keycloak was in a teardown of HM-57.
docker exec -d "$NAME-a" psql -Xq -U postgres -d keycloak -c "SET SESSION AUTHORIZATION keycloak; SELECT pg_sleep(600)"
docker exec -d "$NAME-a" psql -Xq -U postgres -d postgres -c "SELECT pg_sleep(600)"
sleep 2
if output="$(backup "$NAME-a" "keycloak reports search analytics n8n" 1 1 2>&1)" || ! grep -q "other sessions are open" <<<"$output"; then fail "open session: $output"; fi
backup "$NAME-a" "keycloak reports" 0 >/dev/null || fail "a backup of a running environment"
sql "$NAME-a" postgres "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE query LIKE 'SET SESSION%' AND pid <> pg_backend_pid()" >/dev/null
backup "$NAME-a" "keycloak reports search analytics n8n" 1 1 >/dev/null || fail "backup without other sessions"
pass "a backup before a teardown refuses other open sessions"
docker exec -i "$NAME-b" bash -c 'tar -xf - -C /work keycloak.dump reports.dump n8n.dump; for db in keycloak reports n8n; do cp /work/$db.dump /work/$db.copy; done' < "$SCRATCH/backup.tar"
pass "the backup task reads the five databases"
bootstrap "$NAME-b" || fail "restore"
pass "dumps are restored into an empty server"
[[ "$(sql "$NAME-b" keycloak "SELECT tableowner || ':' || (SELECT id FROM realm) FROM pg_tables WHERE tablename = 'realm'")" == keycloak:huellamap ]] || fail "keycloak data or owner"
[[ "$(sql "$NAME-b" reports "SELECT tableowner || ':' || (SELECT ST_AsText(place) FROM report) FROM pg_tables WHERE tablename = 'report'")" == 'reports:POINT(-78.5 -0.2)' ]] || fail "reports data or owner"
[[ "$(sql "$NAME-b" n8n "SELECT tableowner || ':' || (SELECT count(*) FROM automation.event_receipt) FROM pg_tables WHERE tablename = 'event_receipt'")" == automation_owner:1 ]] || fail "n8n data or owner"
pass "data and owners match"
backup "$NAME-b" "keycloak reports n8n" 0 >/dev/null || fail "inventory of the restored server"
docker exec "$NAME-b" cat /work/backup.tar > "$SCRATCH/restored.tar"
sql "$NAME-b" keycloak "INSERT INTO realm VALUES ('extra')"
backup "$NAME-b" keycloak 0 >/dev/null
docker exec "$NAME-b" cat /work/backup.tar > "$SCRATCH/changed.tar"
sql "$NAME-b" keycloak "DELETE FROM realm WHERE id = 'extra'"
PYTHON="$(command -v python3 || command -v python)"
HUELLAMAP_BACKUP_PASSPHRASE="a long passphrase for tests" "$PYTHON" - "$ROOT" "$SCRATCH" <<'CHECK' || fail "inventory or rehearsal"
import json, sys
from pathlib import Path
root, scratch = sys.argv[1:]
sys.path.insert(0, root + "/scripts")
import clean_account as tool
read = lambda name: tool.unpack(Path(scratch, name).read_bytes())
dumps, expected = read("backup.tar")
assert expected["reports"]["public.report"][0] == expected["n8n"]["automation.event_receipt"][0] == 1
restored = {name: expected[name] for name in tool.DATABASES}
assert tool.differences(restored, read("restored.tar")[1]) == []
assert tool.differences({"keycloak": expected["keycloak"]}, read("changed.tar")[1]) == ["keycloak: public.realm"]
vault = tool.Vault(Path(scratch, "vault"))
for name, data in dumps.items():
    vault.write(f"db/{name}.dump", data)
vault.write("inventory.json", json.dumps(expected).encode())
vault.seal({})
vault.verify()
tool.rehearse(vault)
CHECK
pass "restored rows match the inventory, a changed row is found, and the rehearsal restores the five databases"
docker exec "$NAME-b" cp /work/keycloak.copy /work/keycloak.dump
output="$(bootstrap "$NAME-b")" && grep -q 'keycloak: already restored' <<<"$output" || fail "repeating the same restore"
[[ "$(sql "$NAME-b" keycloak 'SELECT count(*) FROM realm')" == 1 ]] || fail "data changed when the restore was repeated"
pass "an interrupted restore can be repeated"
docker exec "$NAME-a" pg_dump -U postgres -Fc -Z1 keycloak | docker exec -i "$NAME-b" bash -c "cat > /work/keycloak.dump"
if bootstrap "$NAME-b" >/dev/null 2>&1; then fail "a second restore overwrote data"; fi
[[ "$(sql "$NAME-b" keycloak 'SELECT count(*) FROM realm')" == 1 ]] || fail "data changed after the refused restore"
pass "a database with tables is never overwritten"
docker exec "$NAME-b" rm /work/keycloak.dump

# Turn on TLS-only authentication and rehearse the separately authorized Search role pilot.
for host in "$NAME-a" "$NAME-b"; do
  docker exec "$host" bash -ec 'sed -i "1i hostnossl all all all reject" "$PGDATA/pg_hba.conf";
    psql -qU postgres -c "SELECT pg_reload_conf()" >/dev/null'
done
# Populate the source with the old Search owner and a durable row before taking the legacy dump.
sql "$NAME-a" search "SET ROLE search; CREATE TABLE generation_lock (id integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY);
  INSERT INTO generation_lock DEFAULT VALUES; CREATE TABLE flyway_schema_history (version text PRIMARY KEY);
  INSERT INTO flyway_schema_history VALUES ('1')"
docker exec "$NAME-a" pg_dump -U postgres -Fc search | docker exec -i "$NAME-b" bash -c 'cat > /work/search.dump'
bootstrap "$NAME-b" 2 1 || fail "restore into split Search roles"
bootstrap "$NAME-b" 2 1 || fail "repeat split Search roles"
search_login() {
  local role="$1" credential="$2"; shift 2
  docker exec -i -e PGHOST=localhost -e PGSSLMODE=verify-full -e PGSSLROOTCERT=/work/rds.pem     -e PGUSER="$role" -e PGPASSWORD="$credential" "$NAME-b" psql -XqAt -v ON_ERROR_STOP=1 -d search "$@"
}
[[ "$(search_login search_migrator secret-SEARCH_MIGRATOR-2 -c 'SELECT session_user, current_user')" == 'search_migrator|search' ]] || fail "migration role"
search_login search_migrator secret-SEARCH_MIGRATOR-2 -c "INSERT INTO flyway_schema_history VALUES ('2')" || fail "migration history"
[[ "$(search_login search_runtime secret-SEARCH_RUNTIME-2 -c 'SELECT count(*) FROM generation_lock')" == 1 ]] || fail "restored Search data"
[[ "$(search_login search_runtime secret-SEARCH_RUNTIME-2 -c 'INSERT INTO generation_lock DEFAULT VALUES RETURNING id')" == 2 ]] || fail "runtime insert or sequence"
for forbidden in 'CREATE TABLE denied (id int)' 'CREATE TEMP TABLE denied (id int)' 'SET ROLE search'   'DELETE FROM flyway_schema_history' 'DROP TABLE generation_lock'; do
  if search_login search_runtime secret-SEARCH_RUNTIME-2 -c "$forbidden" >/dev/null 2>&1; then fail "runtime accepted $forbidden"; fi
done
if search_login search secret-SEARCH-2 -c 'SELECT 1' >/dev/null 2>&1; then fail "owner login"; fi
for setting in PGHOST=wrong.example PGSSLROOTCERT=/work/untrusted.pem; do
  if docker exec -e PGHOST=localhost -e PGHOSTADDR=127.0.0.1 -e PGSSLMODE=verify-full -e PGSSLROOTCERT=/work/rds.pem \
    -e "$setting" -e PGUSER=search_runtime -e PGPASSWORD=secret-SEARCH_RUNTIME-2     "$NAME-b" psql -XqAt -d search -c 'SELECT 1' >/dev/null 2>&1; then fail "TLS accepted $setting"; fi
done
pass "the Search owner cannot log in, and TLS rejects an invalid hostname or trust root"
pass "a legacy Search dump restores with split roles, correct data, and denied runtime DDL and Flyway writes"
backup "$NAME-b" search 1 >/dev/null || fail "backup under split Search roles"
docker exec "$NAME-b" cat /work/backup.tar | docker exec -i "$NAME-a" bash -c 'tar -xf - -C /work search.dump'
sql "$NAME-a" search 'DROP TABLE generation_lock, flyway_schema_history'
bootstrap "$NAME-a" 1 1 || fail "restore split Search backup"
[[ "$(sql "$NAME-a" search 'SELECT count(*) FROM generation_lock')" == 2 ]] || fail "split backup lost data"
pass "the split-role backup restores with the same owner and row count"

# Exercise the released SQL under the identity Flyway will use, then reconcile its runtime grants.
sql "$NAME-b" search 'DROP TABLE generation_lock, flyway_schema_history'
for migration in "$ROOT"/services/search-service/src/main/resources/db/migration/V*.sql; do
  search_login search_migrator secret-SEARCH_MIGRATOR-2 --single-transaction < "$migration" || fail "Search migration SQL"
done
bootstrap "$NAME-b" 2 1 || fail "reconcile roles after Search migrations"
[[ "$(search_login search_runtime secret-SEARCH_RUNTIME-2 -c "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'
  AND tableowner = 'search' AND has_table_privilege(current_user, format('%I.%I', schemaname, tablename), 'SELECT,INSERT,UPDATE,DELETE')")" == 7 ]] ||
  fail "privileges after Search migrations"
pass "released Search migration SQL uses the owner and all seven tables are accessible to the runtime"

# The databases of HM-68 on the same server, with the released migrations of each service under its own login.
extra="map organizations scraper"
if bootstrap "$NAME-a" 1 1 "other" >/dev/null 2>&1; then fail "an unknown database was created"; fi
bootstrap "$NAME-a" 1 1 "$extra" || fail "new databases"
login() {
  docker exec -i -e PGHOST=localhost -e PGSSLMODE=verify-full -e PGSSLROOTCERT=/work/rds.pem -e "PGUSER=$2" -e "PGPASSWORD=secret-${2^^}-1" \
    "$1" psql -XqAt -v ON_ERROR_STOP=1 -d "$3" "${@:4}"
}
declare -A migrations=([map]=services/map-service/src/main/resources/db/migration [organizations]=services/organization-service/src/main/resources/db/migration
  [scraper]=services/scraper-service/src/huellamap_scraper/adapters/postgres/migrations)
for db in $extra; do
  for migration in $(printf '%s\n' "$ROOT/${migrations[$db]}"/*.sql | sort -V); do
    login "$NAME-a" "$db" "$db" --single-transaction < "$migration" || fail "$db: $(basename "$migration")"
  done
done
[[ "$(login "$NAME-a" map map -c "SELECT ST_AsText(ST_SnapToGrid(ST_Point(-78.51, -0.22), 0.1))")" == 'POINT(-78.5 -0.2)' ]] || fail "PostGIS for Map"
for attempt in "map organizations" "organizations scraper" "scraper reports" "reports map"; do
  read -r role db <<<"$attempt"
  if login "$NAME-a" "$role" "$db" -c 'SELECT 1' >/dev/null 2>&1; then fail "$role can open $db"; fi
done
pass "Map, Organization and Scraper migrate in isolated databases of the same server, and Map has PostGIS"
backup "$NAME-a" "$extra" 1 >/dev/null || fail "backup of the new databases"
docker exec "$NAME-a" cat /work/backup.tar | docker exec -i "$NAME-b" bash -c 'tar -xf - -C /work map.dump organizations.dump scraper.dump'
bootstrap "$NAME-b" 1 1 "$extra" || fail "restore of the new databases"
backup "$NAME-b" "$extra" 0 >/dev/null || fail "inventory of the new databases"
for host in "$NAME-a" "$NAME-b"; do docker exec "$host" bash -c "tar -xOf /work/backup.tar map.tsv organizations.tsv scraper.tsv" > "$SCRATCH/$host.tsv"; done
[[ -s "$SCRATCH/$NAME-a.tsv" ]] && diff "$SCRATCH/$NAME-a.tsv" "$SCRATCH/$NAME-b.tsv" || fail "the restored databases are different"
bootstrap "$NAME-a" 1 1 || fail "return to the previous configuration"
[[ "$(sql "$NAME-a" map "SELECT count(*) > 0 FROM pg_tables WHERE tableowner = 'map'")" == t ]] || fail "the rollback removed data"
pass "their backup restores the same rows, and removing them from the configuration keeps the data"
