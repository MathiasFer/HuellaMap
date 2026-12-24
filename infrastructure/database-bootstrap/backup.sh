# Second container of the backup task. scripts/clean_account.py passes this text at run time, so it works with the
# task definition that is already deployed. DATABASES: names to read. DUMP=0 only writes the inventory.
# QUIET=1: no other session may exist, before or after reading, so nothing writes between these dumps and the snapshot.
# The inventory has the rows and a content hash of every table, read in the same snapshot as the dump.
set -euo pipefail
export PGOPTIONS='-c timezone=UTC -c datestyle=ISO -c extra_float_digits=1'
WORK="${WORK:-/work}"
rm -rf "$WORK/out"; mkdir -p "$WORK/out"; cd "$WORK/out"
others() {
  psql -XqAt -d "${DATABASES%% *}" -c "SELECT coalesce(string_agg(DISTINCT usename, ','), '') FROM pg_stat_activity
    WHERE datname = ANY(string_to_array('$DATABASES', ' ')) AND usename <> 'rdsadmin' AND pid <> pg_backend_pid()"
}
quiet() {
  [[ "${QUIET:-0}" == 1 ]] || return 0
  for ((i = 0; i <= $1; i++)); do
    FOUND="$(others)"
    [[ -n "$FOUND" ]] || return 0
    if ((i < $1)); then sleep 10; fi
  done
  echo "ERROR: other sessions are open: $FOUND" >&2; exit 1
}
quiet "${QUIET_TRIES:-30}"
for DB in $DATABASES; do
  export DB
  psql -XqAt -F $'\t' -v ON_ERROR_STOP=1 -v dump="${DUMP:-1}" -d "$DB" <<'SQL'
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT pg_export_snapshot() AS id \gset
\setenv SNAPSHOT :id
\if :dump
\! pg_dump -Fc --snapshot="$SNAPSHOT" -f "$DB.dump" "$DB" && touch "$DB.ok"
\endif
\o | cat > "$DB.tsv"
SELECT name, (xpath('/row/n/text()', x))[1], (xpath('/row/h/text()', x))[1]
FROM (SELECT format('%I.%I', n.nspname, c.relname) AS name, query_to_xml(format(
  'SELECT count(*) AS n, md5(coalesce(string_agg(h, '''' ORDER BY h COLLATE "C"), '''')) AS h FROM (SELECT md5(t::text) AS h FROM %I.%I t) s',
  n.nspname, c.relname), false, true, '') AS x
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE c.relkind = 'r' AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
    AND NOT EXISTS (SELECT FROM pg_depend d WHERE d.objid = c.oid AND d.deptype = 'e')) q ORDER BY name COLLATE "C";
\o
COMMIT;
SQL
  if [[ "${DUMP:-1}" == 1 ]]; then [[ -f "$DB.ok" ]] || { echo "ERROR: $DB was not dumped" >&2; exit 1; }; rm "$DB.ok"; fi
  echo "$DB: $(wc -l < "$DB.tsv") tables"
done
quiet 0
sha256sum -- * > SHA256SUMS
tar -cf ../backup.tar -- *
chmod 644 ../backup.tar
