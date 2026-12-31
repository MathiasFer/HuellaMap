#!/usr/bin/env bash
# The backup of Deduplication (scripts/supabase-backup.py) on two disposable PostgreSQL 17 with pgvector and the roles of Supabase.
# The real project of Supabase is not used.
set -euo pipefail
export MSYS_NO_PATHCONV=1
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && { pwd -W 2>/dev/null || pwd; })"
NAME="hm-supabase-$$"
WORK="$(mktemp -d)"; WORK="$(cd "$WORK" && { pwd -W 2>/dev/null || pwd; })"
SERVICE="$ROOT/services/deduplication-service"
trap 'docker rm -f -v "$NAME-a" "$NAME-b" >/dev/null 2>&1 || :; docker network rm "$NAME" >/dev/null 2>&1 || :; rm -rf "$WORK"' EXIT
pass() { echo "PASS: $1"; }
fail() { echo "FAIL: $1"; exit 1; }
export HUELLAMAP_BACKUP_PASSPHRASE="$(openssl rand -hex 24)" DEDUP_BACKUP_URL
# tool <a|b> <action> [folder]
tool() { DEDUP_BACKUP_URL="postgresql://postgres:test-only@$NAME-$1:5432/postgres" python3 "$ROOT/scripts/supabase-backup.py" "$2" "${3:-$WORK/backup}" --network "$NAME"; }
sql() { docker exec -i "$NAME-$1" psql -h 127.0.0.1 -U postgres -XqAt -v ON_ERROR_STOP=1; }
refused() { if out="$(tool "$2" "$3" "${4:-$WORK/backup}" 2>&1)"; then fail "$1"; fi; [[ "$out" == *"$5"* ]] || fail "$1: $out"; pass "$1"; }

docker network create "$NAME" >/dev/null
for side in a b; do
  docker run -d --name "$NAME-$side" --network "$NAME" -e POSTGRES_PASSWORD=test-only \
    -v "$SERVICE/dev/supabase-roles.sql:/docker-entrypoint-initdb.d/roles.sql:ro" pgvector/pgvector:pg17 >/dev/null
done
for side in a b; do for _ in $(seq 1 60); do if docker exec "$NAME-$side" pg_isready -q -h 127.0.0.1 -U postgres; then break; fi; sleep 1; done; done

{ echo 'CREATE SCHEMA dedup; CREATE TABLE dedup.schema_history (version integer PRIMARY KEY, checksum text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now());'
  cat "$SERVICE/src/dedup/adapters/migrations/V1__deduplication.sql"
  cat <<'SQL'
INSERT INTO dedup.schema_history VALUES (1, 'test');
INSERT INTO dedup.embedding_model VALUES ('test-model', 3, true);
INSERT INTO dedup.assessment (post_id, revision, result, recommendation, event)
  SELECT gen_random_uuid(), 1, 'NEW', 'REVIEW', jsonb_build_object('text', 'ñandú "' || n || E'"\nsegunda línea') FROM generate_series(1, 300) n;
SQL
} | sql a

tool a backup > "$WORK/log"
grep -q "assessment: 300 rows" "$WORK/log" || fail "the backup counts the rows"
if grep -rqa "segunda" "$WORK/backup"; then fail "the backup is encrypted"; fi
tool a verify >/dev/null
pass "an encrypted backup with the rows and hash of each table"
refused "a backup never overwrites another one" a backup "$WORK/backup" "must be empty"
refused "a restore never replaces a schema" a restore "$WORK/backup" "already has the schema"

cp -r "$WORK/backup" "$WORK/damaged"; printf x >> "$WORK/damaged/db/dedup.dump.gpg"
refused "a damaged backup is not restored" b restore "$WORK/damaged" "missing or damaged"
HUELLAMAP_BACKUP_PASSPHRASE="$(openssl rand -hex 24)" refused "another passphrase does not open it" b restore "$WORK/backup" "gpg"

tool b restore >/dev/null
for side in a b; do echo "SELECT md5(string_agg(t::text, '|' ORDER BY post_id)) FROM dedup.assessment t" | sql "$side"; done | uniq | wc -l | grep -qx " *1" || fail "same content"
[[ "$(echo "SELECT count(*) FROM pg_class WHERE relnamespace = 'dedup'::regnamespace AND relkind = 'r' AND NOT relrowsecurity" | sql b)" \
  == "$(echo "SELECT count(*) FROM pg_class WHERE relnamespace = 'dedup'::regnamespace AND relkind = 'r' AND NOT relrowsecurity" | sql a)" ]] || fail "row security"
pass "a restore in an empty project has the same data and protection"
# The keys and the checks came back too.
if echo "INSERT INTO dedup.assessment SELECT post_id, revision, 'NEW', 'REVIEW', '{}' FROM dedup.assessment LIMIT 1" | sql b 2>/dev/null; then fail "primary key"; fi
if echo "INSERT INTO dedup.assessment VALUES (gen_random_uuid(), 1, 'OTHER', 'REVIEW', '{}')" | sql b 2>/dev/null; then fail "check"; fi
pass "the restored tables keep their keys and checks"

export DEDUP_BACKUP_URL
for case in "postgresql://u:p@db.example.org:6543/postgres|transaction pooler" "postgresql://u:p@db.example.org:5432/postgres|DEDUP_BACKUP_CA" "postgresql://u:p@db.example.org/postgres?sslmode=disable|must not have options"; do
  DEDUP_BACKUP_URL="${case%%|*}"
  if out="$(python3 "$ROOT/scripts/supabase-backup.py" backup "$WORK/other" 2>&1)"; then fail "$case"; fi
  [[ "$out" == *"${case##*|}"* && "$out" != *"u:p@"* ]] || fail "$case: $out"
done
pass "a remote address needs the CA and the session pooler, and it is not printed"
