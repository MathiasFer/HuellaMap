#!/usr/bin/env bash
# HM-38: copy the live QA n8n SQLite database into the dedicated RDS database `n8n` (role n8n).
# Runs as root on the QA data host. Requires an empty `public` schema in RDS (use the retained
# rollback.sql of a previous run first). Keeps the live instance untouched; the switch itself is
# scripts/qa-n8n-cutover.sh. Legacy IDs longer than PostgreSQL's varchar(16) are remapped
# deterministically: sha256("huellamap-n8n:" + id)[:16] (workflow f27cc3ed279a3e43,
# credential 6ab4332d53793b2a); the mapping is retained as id-mapping.json.
set -euo pipefail
umask 077
stamp=$(date -u +%Y%m%dT%H%M%SZ)
keep=/mnt/huellamap-data/hm38-n8n-restore.$stamp      # retained: SQLite backup, dump, rollback
work=$(mktemp -d /mnt/huellamap-data/hm38-work.XXXXXX)
net=hm38-n8n-pg-$stamp
mkdir -p "$keep"
cleanup(){ docker rm -f "$net" >/dev/null 2>&1 || :; docker network rm "$net" >/dev/null 2>&1 || :; rm -rf "$work"; unset PGPASSWORD || :; }
trap cleanup EXIT

image=$(docker inspect -f '{{.Image}}' huellamap-qa-n8n)
pg=$(docker inspect -f '{{.Image}}' huellamap-qa-postgres)
src=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/home/node/.n8n"}}{{.Source}}{{end}}{{end}}' huellamap-qa-n8n)
test -f "$src/database.sqlite"

# 1. Consistent online backup of the live SQLite database (retained).
python3 - "$src/database.sqlite" "$keep/database.sqlite" <<'PY'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
assert dst.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
dst.close(); src.close()
PY
sha256sum "$keep/database.sqlite" > "$keep/database.sqlite.sha256"
read -r src_wf src_cred src_mig < <(python3 - "$keep/database.sqlite" <<'PY'
import sqlite3, sys
c = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
print(*(c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("workflow_entity", "credentials_entity", "migrations")))
PY
)
echo "sqlite backup ok: workflows=$src_wf credentials=$src_cred migrations=$src_mig"

# 2. Export entities from the backup copy, offline.
docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' huellamap-qa-n8n | sed -n '/^N8N_ENCRYPTION_KEY=./p' > "$work/key.env"
test -s "$work/key.env"
mkdir -p "$work/source" "$work/export"
cp "$keep/database.sqlite" "$work/source/database.sqlite"
chown -R 1000:1000 "$work/source" "$work/export"
docker run --rm --network none --env-file "$work/key.env" -v "$work/source:/home/node/.n8n" -v "$work/export:/export" \
  "$image" export:entities --outputDir=/export > "$work/export.log" 2>&1 || { tail -5 "$work/export.log" | cut -c1-160; exit 2; }

# 2b. PostgreSQL n8n IDs are varchar(16): map the two legacy IDs to deterministic 16-character
#     IDs and rewrite their exact references (Codex's verified rehearsal); keep the mapping.
archive=$(find "$work/export" -name entities.zip | head -1); test -f "$archive"
mkdir -p "$work/import"
python3 - "$archive" "$work/import/entities.zip" "$keep/id-mapping.json" "$work/key.env" <<'PY'
import hashlib, json, os, subprocess, sys, zipfile
a, b, mapping, key = sys.argv[1:]
os.environ["N8N_ENCRYPTION_KEY"] = open(key).read().partition("=")[2].rstrip("\r\n")
def transform(blob, decrypt=False):
    command = ["openssl", "enc", "-aes-256-cbc", "-md", "md5", "-a", "-A", "-pass", "env:N8N_ENCRYPTION_KEY"]
    if decrypt:
        command.append("-d")
    return subprocess.run(command, input=blob, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
def records(blob):
    return [json.loads(line) for packet in blob.splitlines() if packet.strip()
            for line in transform(packet, True).splitlines() if line.strip()]
with zipfile.ZipFile(a) as src, zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as dst:
    ids = {}
    for table in ("workflowentity.jsonl", "credentialsentity.jsonl"):
        rows = records(src.read(table))
        for row in rows:
            if len(row["id"]) > 16:
                ids[row["id"]] = hashlib.sha256(("huellamap-n8n:" + row["id"]).encode()).hexdigest()[:16]
    embedded = []
    def rewrite(value, path="$"):
        if isinstance(value, str):
            if value in ids:
                return ids[value]
            if any(key in value for key in ids):
                if value[:1] in "{[":
                    try:
                        nested = json.loads(value)
                    except ValueError:
                        nested = None
                    if nested is not None:
                        return json.dumps(rewrite(nested, path + "<json>"), ensure_ascii=False)
                embedded.append(f"{current}:{path} (len {len(value)})")
            return value
        if isinstance(value, list):
            return [rewrite(item, f"{path}[{i}]") for i, item in enumerate(value)]
        if isinstance(value, dict):
            return {rewrite(key, path + ".<key>"): rewrite(item, f"{path}.{key}") for key, item in value.items()}
        return value
    for name in src.namelist():
        current = name
        data = src.read(name)
        if name.endswith(".jsonl"):
            data = transform("".join(json.dumps(rewrite(row, "$"), ensure_ascii=False) + "\n"
                                     for row in records(data)).encode())
        dst.writestr(name, data)
if embedded:
    print("embedded legacy references (no values):", *sorted(set(embedded))[:20], sep="\n  ")
    raise SystemExit(5)
json.dump(ids, open(mapping, "w"), indent=1)
print(f"mapped {len(ids)} legacy IDs to 16 characters")
PY
chown -R 1000:1000 "$work/import"

# 3. Import into a disposable PostgreSQL on an internal network.
docker network create --internal "$net" >/dev/null
printf 'POSTGRES_PASSWORD=%s\nPOSTGRES_DB=n8n\n' "$(head -c 24 /dev/urandom | base64 | tr -dc A-Za-z0-9)" > "$work/pg.env"
docker run -d --name "$net" --network "$net" --env-file "$work/pg.env" "$pg" >/dev/null
for i in $(seq 1 40); do docker exec "$net" pg_isready -h 127.0.0.1 -U postgres -d n8n >/dev/null 2>&1 && break; sleep 1; done
set -a; . "$work/pg.env"; set +a
docker run --rm --network "$net" --env-file "$work/key.env" -e DB_TYPE=postgresdb -e DB_POSTGRESDB_HOST="$net" \
  -e DB_POSTGRESDB_DATABASE=n8n -e DB_POSTGRESDB_USER=postgres -e DB_POSTGRESDB_PASSWORD="$POSTGRES_PASSWORD" \
  -v "$work/import:/export" "$image" import:entities --inputDir=/export --truncateTables > "$work/import.log" 2>&1 \
  || { grep -Ei 'error|denied|violates|too long' "$work/import.log" | cut -c1-160 | tail -4; exit 3; }
q(){ docker exec "$net" psql -U postgres -d n8n -XAt -v ON_ERROR_STOP=1 -c "$1"; }
iso="$(q 'SELECT (SELECT count(*) FROM workflow_entity)||chr(32)||(SELECT count(*) FROM credentials_entity)')"
test "$iso" = "$src_wf $src_cred" || { echo "isolated counts $iso differ from SQLite"; exit 4; }
rel=$(q 'SELECT (SELECT count(*) FROM shared_workflow JOIN workflow_entity ON "workflowId"=id)||chr(32)||(SELECT count(*) FROM shared_credentials JOIN credentials_entity ON "credentialsId"=id)||chr(32)||(SELECT count(*) FROM workflow_history JOIN workflow_entity ON "workflowId"=id)')
test "$rel" = "$src_wf $src_cred $src_wf" || echo "note: relations shares/history = $rel"
docker run --rm --network "$net" --env-file "$work/key.env" -e DB_TYPE=postgresdb -e DB_POSTGRESDB_HOST="$net" \
  -e DB_POSTGRESDB_DATABASE=n8n -e DB_POSTGRESDB_USER=postgres -e DB_POSTGRESDB_PASSWORD="$POSTGRES_PASSWORD" \
  --tmpfs /verified:rw,uid=1000,gid=1000,mode=0700 --entrypoint sh "$image" -ec \
  'n8n export:credentials --all --decrypted --output=/verified/c.json >/dev/null 2>&1; node -e "const a=require(process.argv[1]); if(!a.length || a.some(c => !c.data || !Object.keys(c.data).length)) process.exit(1)" /verified/c.json' \
  || { echo 'credential decryptability check failed'; exit 4; }
echo "isolated relations (workflow shares, credential shares, history) = $rel; credentials decrypt with the live key"
ids_iso=$(q "SELECT md5(coalesce(string_agg(id, ',' ORDER BY id),'')) FROM (SELECT id FROM workflow_entity UNION ALL SELECT id FROM credentials_entity) s")
echo "isolated import ok: $iso"

# 4. Dump without owners/privileges; restore list without schema, comment or extension entries.
docker exec "$net" pg_dump -U postgres -d n8n -Fc --no-owner --no-privileges > "$keep/n8n-public.dump"
sha256sum "$keep/n8n-public.dump" > "$keep/n8n-public.dump.sha256"
docker run --rm -v "$keep:/k:ro" --entrypoint pg_restore "$pg" -l /k/n8n-public.dump | grep -vE '^[0-9]+; [0-9]+ [0-9]+ (SCHEMA|COMMENT|EXTENSION) ' | grep -E '^;|^[0-9]+; [0-9]+ [0-9]+ [A-Z ]+ public ' | grep -vE 'spatial_ref_sys|geometry_columns|geography_columns' > "$keep/restore.list"
grep -q " TABLE public workflow_entity " "$keep/restore.list" && grep -q " TABLE DATA public credentials_entity " "$keep/restore.list" || { echo "restore list misses n8n tables"; exit 8; }
echo "restore list: $(grep -c "^[0-9]" "$keep/restore.list") entries, $(grep -c " TABLE public " "$keep/restore.list") tables, all in public"

# 5. Restore into RDS as the dedicated n8n role (no superuser), in one transaction.
curl -fsS --max-time 20 https://truststore.pki.rds.amazonaws.com/us-east-1/us-east-1-bundle.pem -o "$work/ca.pem"
printf '%s  %s\n' b1711d12bae51838581281e23b6cb97b1074016873b4dafc80ed14002462dd77 "$work/ca.pem" | sha256sum -c --status
export PGPASSWORD="$(aws ssm get-parameter --with-decryption --name /huellamap/qa/automation/N8N_DB_PASSWORD --region us-east-1 --query Parameter.Value --output text)"
h=huellamap-qa-postgres.cqarz6u49ade.us-east-1.rds.amazonaws.com
conn="host=$h port=5432 dbname=n8n user=n8n sslmode=verify-full sslrootcert=/tmp/ca.pem connect_timeout=10"
rds(){ docker run --rm --network host -v "$work/ca.pem:/tmp/ca.pem:ro" -e PGPASSWORD --entrypoint psql "$pg" "$conn" -XAt -v ON_ERROR_STOP=1 -c "$1"; }
test "$(rds "SELECT count(*) FROM pg_tables WHERE schemaname='public'")" = 0 || { echo 'RDS public schema is not empty; stopping'; exit 5; }
cat > "$keep/rollback.sql" <<'SQL'
-- HM-38 rollback: removes only the n8n objects restored into public (automation schema untouched).
BEGIN;
DO $$ DECLARE r record; BEGIN
  FOR r IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tableowner = current_user LOOP
    EXECUTE format('DROP TABLE IF EXISTS public.%I CASCADE', r.tablename); END LOOP;
  FOR r IN SELECT sequence_name FROM information_schema.sequences WHERE sequence_schema = 'public' LOOP
    EXECUTE format('DROP SEQUENCE IF EXISTS public.%I CASCADE', r.sequence_name); END LOOP;
  FOR r IN SELECT t.typname FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
           WHERE n.nspname = 'public' AND t.typtype = 'e' AND pg_get_userbyid(t.typowner) = current_user LOOP
    EXECUTE format('DROP TYPE IF EXISTS public.%I CASCADE', r.typname); END LOOP;
END $$;
COMMIT;
SQL
docker run --rm --network host -v "$work/ca.pem:/tmp/ca.pem:ro" -v "$keep:/k:ro" -e PGPASSWORD --entrypoint pg_restore "$pg" \
  --dbname="$conn" --no-owner --no-privileges --single-transaction --exit-on-error -L /k/restore.list /k/n8n-public.dump \
  > "$work/restore.log" 2>&1 || { grep -Ei 'error|denied' "$work/restore.log" | cut -c1-200 | tail -5; exit 6; }

# 6. Verify RDS against the SQLite source.
rds_counts="$(rds 'SELECT (SELECT count(*) FROM workflow_entity)||chr(32)||(SELECT count(*) FROM credentials_entity)')"
ids_rds=$(rds "SELECT md5(coalesce(string_agg(id, ',' ORDER BY id),'')) FROM (SELECT id FROM workflow_entity UNION ALL SELECT id FROM credentials_entity) s")
mig_rds=$(rds 'SELECT count(*) FROM migrations')
auto=$(rds "SELECT count(*) FROM pg_tables WHERE schemaname='automation'")
test "$rds_counts" = "$src_wf $src_cred" && test "$ids_rds" = "$ids_iso" || { echo "RDS verification failed ($rds_counts)"; exit 7; }
echo "rds restore ok: workflows/credentials=$rds_counts ids_match=yes migrations=$mig_rds automation_tables=$auto owner=$(rds "SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname='public'")"
echo "retained: $keep (database.sqlite + sha256, n8n-public.dump + sha256, restore.list, rollback.sql)"
echo "live n8n still on SQLite: $(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' huellamap-qa-n8n | grep -c '^DB_TYPE=postgresdb' || :) postgres settings"
