#!/usr/bin/env bash
# HM-38: switch the running QA n8n from SQLite to the restored RDS database, or roll back.
# Runs as root on the QA data host with the repository's n8n files staged in $STAGE:
#   compose.yaml, n8n-remote.sh, deploy.env (automation/n8n/environments/qa.env).
#
#   qa-n8n-cutover.sh cutover <restore-dir>   restore-dir from scripts/qa-n8n-sqlite-to-postgres.sh
#   qa-n8n-cutover.sh rollback <backup-dir>   backup-dir printed by the cutover
#
# Cutover: stop n8n (freeze), prove the SQLite state equals the backup restored into RDS, prove RDS
# holds the migrated workflow and credential, keep the current files, deploy the PostgreSQL
# configuration (same image, encryption key, credentials and workflow; no import), verify the
# running instance. Any failure before the switch restarts the original SQLite instance. The
# SQLite database is never modified, so rollback is: restore the previous files and restart.
set -euo pipefail
umask 077
MODE="${1:?usage: qa-n8n-cutover.sh cutover <restore-dir> | rollback <backup-dir>}"
ARG="${2:?restore or backup directory required}"
DIR=/opt/huellamap/n8n
STAGE="${STAGE:-/tmp/hm38-n8n-stage}"
CONTAINER=huellamap-qa-n8n
DATA=/mnt/huellamap-data/n8n
WORKFLOW_ID=f27cc3ed279a3e43
CREDENTIAL_ID=6ab4332d53793b2a

compose() { (cd "$DIR" && docker compose -p huellamap-qa-n8n "$@"); }

state_digest() {  # logical state that the restore copied: workflows, credentials, users, shares, projects
  python3 - "$1" <<'PY'
import hashlib, sqlite3, sys
c = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
h = hashlib.sha256()
for table in ("workflow_entity", "credentials_entity", "user", "shared_workflow", "shared_credentials",
              "project", "project_relation", "settings", "webhook_entity", "workflow_history"):
    for row in c.execute(f'SELECT * FROM "{table}" ORDER BY 1, 2'):
        h.update(repr(row).encode())
print(h.hexdigest())
PY
}

case "$MODE" in
  cutover)
    RESTORE="$ARG"
    for f in compose.yaml n8n-remote.sh deploy.env; do test -s "$STAGE/$f"; done
    test -s "$RESTORE/database.sqlite" && test -s "$RESTORE/id-mapping.json"
    grep -q "^N8N_WORKFLOW_ID=$WORKFLOW_ID$" "$STAGE/deploy.env"
    [[ "$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$CONTAINER")" == huellamap-qa-n8n ]]
    backup="/mnt/huellamap-data/hm38-n8n-cutover.$(date -u +%Y%m%dT%H%M%SZ)"
    mkdir -p "$backup"
    cp -a "$DIR/compose.yaml" "$DIR/.env" "$DIR/deploy.env" "$DIR/n8n-remote.sh" "$backup/"
    echo "previous files kept in $backup"

    docker stop "$CONTAINER" >/dev/null
    echo "n8n stopped (freeze)"
    restart_sqlite() { docker start "$CONTAINER" >/dev/null; echo "cutover aborted; original SQLite instance restarted"; }
    trap restart_sqlite ERR
    [[ "$(state_digest "$DATA/database.sqlite")" == "$(state_digest "$RESTORE/database.sqlite")" ]] \
      || { echo "SQLite changed since the restore: rerun the restore first"; false; }
    echo "PASS SQLite state equals the restored backup"

    curl -fsS --max-time 20 "$(sed -n 's/^N8N_DB_CA_URL=//p' "$STAGE/deploy.env")" -o /tmp/hm38-rds-ca.pem
    printf '%s  %s\n' "$(sed -n 's/^N8N_DB_CA_SHA256=//p' "$STAGE/deploy.env")" /tmp/hm38-rds-ca.pem | sha256sum -c --status
    PGPASSWORD="$(aws ssm get-parameter --region us-east-1 --with-decryption \
      --name /huellamap/qa/automation/N8N_DB_PASSWORD --query Parameter.Value --output text)"
    export PGPASSWORD
    pg=$(docker inspect -f '{{.Image}}' huellamap-qa-postgres)
    host=$(sed -n 's/^N8N_DB_HOST=//p' "$STAGE/deploy.env")
    found=$(docker run --rm --network host -e PGPASSWORD -v /tmp/hm38-rds-ca.pem:/ca.pem:ro --entrypoint psql "$pg" \
      "host=$host dbname=n8n user=n8n sslmode=verify-full sslrootcert=/ca.pem connect_timeout=10" -XAt -c \
      "SELECT (SELECT count(*) FROM workflow_entity WHERE id='$WORKFLOW_ID' AND active)||' '||(SELECT count(*) FROM credentials_entity WHERE id='$CREDENTIAL_ID')")
    unset PGPASSWORD; rm -f /tmp/hm38-rds-ca.pem
    [[ "$found" == "1 1" ]] || { echo "RDS does not hold the migrated workflow and credential"; false; }
    echo "PASS RDS holds the active migrated workflow and its credential"

    install -m 0600 "$STAGE/deploy.env" "$DIR/deploy.env"
    install -m 0700 "$STAGE/n8n-remote.sh" "$DIR/n8n-remote.sh"
    install -m 0644 "$STAGE/compose.yaml" "$DIR/compose.yaml"
    trap - ERR
    if ! "$DIR/n8n-remote.sh" --environment qa --mode deploy --config-file "$DIR/deploy.env" \
       || ! "$DIR/n8n-remote.sh" --environment qa --mode verify --config-file "$DIR/deploy.env"; then
      echo "PostgreSQL instance failed verification; rolling back"
      "$0" rollback "$backup"; exit 1
    fi
    [[ "$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$CONTAINER" | grep -c '^DB_TYPE=postgresdb$')" == 1 ]]
    echo "PASS running instance uses PostgreSQL; SQLite kept unchanged for rollback; backup $backup"
    ;;
  rollback)
    backup="$ARG"
    for f in compose.yaml .env deploy.env n8n-remote.sh; do test -s "$backup/$f"; done
    cp -a "$backup/compose.yaml" "$backup/.env" "$backup/deploy.env" "$backup/n8n-remote.sh" "$DIR/"
    compose up -d --remove-orphans
    for _ in $(seq 1 60); do
      [[ "$(curl -s -o /dev/null -w '%{http_code}' -m 3 http://127.0.0.1:5678/healthz || :)" == 200 ]] && break
      sleep 5
    done
    [[ "$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$CONTAINER" | grep -c '^DB_TYPE=postgresdb$' || :)" == 0 ]]
    echo "rolled back: n8n runs on the unchanged SQLite database"
    ;;
  *) echo "unknown mode $MODE"; exit 2 ;;
esac
