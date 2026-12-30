#!/usr/bin/env bash
# Second container of the database bootstrap task. Creates the five application databases on a private
# PostgreSQL 16, with one restricted owner each, PostGIS and the n8n automation schema. Optionally restores
# keycloak, reports and n8n from custom-format dumps. It can be repeated: SSM is the source of every password,
# and a restore is refused if the database already has tables, unless they come from the same dump.
#
#   PGHOST, PGSSLMODE, PGSSLROOTCERT, PGUSER, PGPASSWORD   administrator connection
#   PASSWORD_<ROLE>                                        application passwords
#   AUTOMATION_SCHEMA                                      automation-schema.sql, gzip and base64
#   EXTRA_DATABASES                                        optional: map, organizations and scraper (HM-68), on the same server
set -euo pipefail
export PGOPTIONS='-c client_min_messages=warning'

WORK="${WORK:-/work}"
DATABASES=(keycloak reports search analytics n8n)
read -ra EXTRA <<<"${EXTRA_DATABASES:-}"
for db in "${EXTRA[@]}"; do
  case "$db" in map|organizations|scraper) ;; *) echo "Unknown database: $db" >&2; exit 1 ;; esac
done
DATABASES+=("${EXTRA[@]}")
LOGINS=("${DATABASES[@]}" automation_workflow)
SEARCH_ROLE_ISOLATION="${SEARCH_ROLE_ISOLATION:-0}"
case "$SEARCH_ROLE_ISOLATION" in
  0) ;;
  1) LOGINS=(keycloak reports search_runtime search_migrator analytics n8n "${EXTRA[@]}" automation_workflow) ;;
  *) echo "Invalid SEARCH_ROLE_ISOLATION" >&2; exit 1 ;;
esac

fail() { echo "ERROR: $1" >&2; exit 1; }
admin() { psql -XqAt -v ON_ERROR_STOP=1 -d "$1" "${@:2}"; }
password() { local name="PASSWORD_${1^^}"; printf '%s' "${!name:?$name is required}"; }
tables() {
  admin "$1" -c "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p') AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
      AND NOT EXISTS (SELECT FROM pg_depend d WHERE d.objid = c.oid AND d.deptype = 'e')"
}

for role in "${LOGINS[@]}"; do password "$role" >/dev/null; done
[[ "${PGSSLMODE:-}" == verify-full ]] || fail "verify-full is required"
[[ "$(admin postgres -c 'SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()')" == t ]] || fail "TLS is required"

# The restore writes its checksum in the same transaction, so an interrupted run can be repeated.
restored() { admin postgres -c "SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = '$1'"; }

# Refuse before changing anything.
for db in "${DATABASES[@]}"; do
  [[ -f "$WORK/$db.dump" ]] || continue
  if [[ "$(admin postgres -c "SELECT count(*) FROM pg_database WHERE datname = '$db'")" == 1 && "$(tables "$db")" != 0 ]]; then
    if [[ "$(restored "$db")" == "restored $(sha256sum < "$WORK/$db.dump" | cut -d' ' -f1)" ]]; then
      rm -f "$WORK/$db.dump"; echo "$db: already restored from this dump"; continue
    fi
    fail "$db already has tables; it will not be overwritten"
  fi
done

admin postgres -c "GRANT CONNECT ON DATABASE postgres TO CURRENT_USER" \
  -c "REVOKE CONNECT ON DATABASE postgres, template1 FROM PUBLIC"

ROLE_NAMES=("${LOGINS[@]}" automation_owner)
if [[ "$SEARCH_ROLE_ISOLATION" == 1 ]]; then ROLE_NAMES+=(search); fi
for role in "${ROLE_NAMES[@]}"; do
  login=LOGIN
  if [[ "$role" == automation_owner || ( "$role" == search && "$SEARCH_ROLE_ISOLATION" == 1 ) ]]; then login=NOLOGIN; fi
  admin postgres <<SQL
SELECT 'CREATE ROLE $role $login NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '$role') \gexec
GRANT $role TO CURRENT_USER WITH INHERIT TRUE, SET TRUE;
SQL
done
for role in "${LOGINS[@]}"; do
  # \password hashes in the client, so the server never receives or logs the clear text.
  value="$(password "$role")"
  printf '%s\n%s\n' "$value" "$value" | admin postgres -c "\\password $role" >/dev/null 2>&1 || fail "could not set the password of $role"
done

for db in "${DATABASES[@]}"; do
  admin postgres <<SQL
SELECT 'CREATE DATABASE $db OWNER $db TEMPLATE template0'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '$db') \gexec
REVOKE CONNECT ON DATABASE $db FROM PUBLIC;
GRANT CONNECT ON DATABASE $db TO $db;
SQL
done
if [[ "$SEARCH_ROLE_ISOLATION" == 1 ]]; then
  admin postgres --single-transaction <<'SQL'
ALTER ROLE search NOLOGIN;
ALTER ROLE search_runtime LOGIN;
ALTER ROLE search_migrator LOGIN;
GRANT CONNECT ON DATABASE search TO search_runtime, search_migrator;
GRANT search TO search_migrator WITH INHERIT FALSE, SET TRUE;
ALTER ROLE search_migrator IN DATABASE search SET role TO search;
SQL
fi
admin reports -c "CREATE EXTENSION IF NOT EXISTS postgis"
# On RDS only the administrator can create it. The migration of Map then finds it.
if [[ " ${EXTRA[*]} " == *" map "* ]]; then admin map -c "CREATE EXTENSION IF NOT EXISTS postgis"; fi
admin postgres -c "GRANT CONNECT ON DATABASE n8n TO automation_workflow" -c "GRANT CREATE ON DATABASE n8n TO automation_owner"

for db in "${DATABASES[@]}"; do
  [[ -f "$WORK/$db.dump" ]] || continue
  # PostGIS already exists, and its spatial_ref_sys table cannot be written by the RDS administrator.
  # RDS adds internal pg_attver options to its dumps.
  pg_restore -l "$WORK/$db.dump" | grep -vE '^[0-9]+; [0-9]+ [0-9]+ (EXTENSION|COMMENT - EXTENSION|TABLE DATA public spatial_ref_sys) ' > "$WORK/$db.list"
  pg_restore -L "$WORK/$db.list" -f - "$WORK/$db.dump" |
    sed -E '/^ALTER TABLE ONLY .* SET \(pg_attver=[0-9]+\);$/d' |
    cat - <(printf '\nCOMMENT ON DATABASE %s IS '"'restored %s'"';\n' "$db" "$(sha256sum < "$WORK/$db.dump" | cut -d' ' -f1)") |
    admin "$db" --single-transaction >/dev/null || fail "could not restore $db; nothing was kept"
  rm -f "$WORK/$db.dump"
  echo "$db: restored $(tables "$db") tables"
done

base64 -d <<<"${AUTOMATION_SCHEMA:?}" | gzip -d | admin n8n >/dev/null
admin postgres -c "REVOKE CREATE ON DATABASE n8n FROM automation_owner"

if [[ "$SEARCH_ROLE_ISOLATION" == 1 ]]; then
  # Existing and new dumps retain the search owner. Run this after restore and after controlled Flyway migrations.
  admin search --single-transaction <<'SQL'
REVOKE ALL ON DATABASE search FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO search_runtime;
ALTER DEFAULT PRIVILEGES FOR ROLE search REVOKE ALL ON TABLES FROM search_runtime;
ALTER DEFAULT PRIVILEGES FOR ROLE search REVOKE ALL ON SEQUENCES FROM search_runtime;
ALTER DEFAULT PRIVILEGES FOR ROLE search REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE search REVOKE USAGE ON TYPES FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM search_runtime;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM search_runtime;
SELECT format('GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE %s TO search_runtime', to_regclass('public.' || name))
FROM unnest(ARRAY['projection_state','processed_event','index_operation','index_generation',
                  'generation_barrier','generation_lock','dead_letter_event']) AS names(name)
WHERE to_regclass('public.' || name) IS NOT NULL \gexec
SELECT format('GRANT USAGE ON SEQUENCE %s TO search_runtime', seq)
FROM (
  SELECT DISTINCT pg_get_serial_sequence(format('%I.%I', n.nspname, c.relname), a.attname) AS seq
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
  JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
  WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
    AND has_table_privilege('search_runtime', c.oid, 'INSERT')
) AS owned_sequences WHERE seq IS NOT NULL \gexec
SQL
  [[ "$(admin search -c "SELECT NOT EXISTS (SELECT FROM pg_roles WHERE rolname <> 'search_runtime'
      AND pg_has_role('search_runtime', oid, 'MEMBER'))
    AND NOT has_schema_privilege('search_runtime', 'public', 'CREATE')
    AND NOT has_database_privilege('search_runtime', 'search', 'TEMP')")" == t ]] || fail "Search runtime has owner privileges"
fi

# Every application role reaches its own database over TLS, and no other.
for role in "${LOGINS[@]}"; do
  own="$role"
  case "$role" in
    automation_workflow) own=n8n ;;
    search_runtime|search_migrator) own=search ;;
  esac
  export PGUSER_APP="$role" PGPASSWORD_APP; PGPASSWORD_APP="$(password "$role")"
  app() { PGUSER="$PGUSER_APP" PGPASSWORD="$PGPASSWORD_APP" psql -XqAt -v ON_ERROR_STOP=1 -d "$own" -c "$1"; }
  [[ "$(app "SET ROLE NONE; SELECT s.ssl AND NOT (r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls)
    FROM pg_stat_ssl s, pg_roles r WHERE s.pid = pg_backend_pid() AND r.rolname = session_user")" == t ]] || fail "$role has an unexpected session"
  reachable="$(app "SELECT string_agg(datname, ',') FROM pg_database
    WHERE datallowconn AND has_database_privilege(session_user, datname, 'CONNECT')")"
  [[ "$reachable" == "$own" ]] || fail "$role can connect to: $reachable"
  if [[ "$SEARCH_ROLE_ISOLATION" == 1 ]]; then
    denied=""
    case "$role" in
      keycloak) denied=reports ;;
      reports) denied=keycloak ;;
      search_runtime) denied=analytics ;;
    esac
    if [[ -n "$denied" ]]; then
      if result="$(PGUSER="$role" PGPASSWORD="$PGPASSWORD_APP" psql -XqAt -d "$denied" -c 'SELECT 1' 2>&1)"; then
        fail "Cross-database login unexpectedly succeeded for $role"
      fi
      [[ "$result" == *"permission denied for database"* ]] || fail "Cross-database denial could not be verified for $role"
    fi
    if [[ "$role" == search_runtime ]]; then
      if result="$(PGSSLMODE=disable PGUSER="$role" PGPASSWORD="$PGPASSWORD_APP" psql -XqAt -d search -c 'SELECT 1' 2>&1)"; then
        fail "Search accepted a plaintext connection"
      fi
      [[ "$result" == *"no encryption"* || "$result" == *"SSL off"* ]] || fail "Plaintext rejection could not be verified"
    fi
  fi
done
[[ "$(admin n8n -c "SELECT has_function_privilege('automation_workflow', 'automation.claim_event(uuid,uuid,text,integer,timestamptz)', 'EXECUTE')
  AND NOT has_table_privilege('automation_workflow', 'automation.event_receipt', 'SELECT')")" == t ]] || fail "n8n automation permissions are wrong"
[[ "$(admin reports -c "SELECT ST_SRID(ST_SetSRID(ST_MakePoint(-78.5, -0.2), 4326))")" == 4326 ]] || fail "PostGIS is not working"
if [[ " ${EXTRA[*]} " == *" map "* ]]; then
  # As Map does it: with its own role, distances in metres and a spatial index.
  [[ "$(PGUSER=map PGPASSWORD="$(password map)" psql -XqAt -v ON_ERROR_STOP=1 -d map -c "CREATE TEMP TABLE probe (place geography(Point, 4326));
    CREATE INDEX ON probe USING gist (place); INSERT INTO probe VALUES ('POINT(-78.5 -0.2)');
    SELECT ST_DWithin(place, 'POINT(-78.5 -0.201)'::geography, 200) FROM probe")" == t ]] || fail "Map cannot use PostGIS"
fi
echo "Database bootstrap complete: ${DATABASES[*]}"
