#!/usr/bin/env bash
# Host-side n8n deployment interface for HM-37.
#
# Runs on the persistent data host (pushed and invoked over SSM by
# scripts/deploy-n8n.sh). Non-interactive and idempotent:
#   * secrets are read from the environment-specific SSM prefix on every run;
#   * the persistent n8n volume and encryption key are never recreated;
#   * `docker compose up -d` only recreates a container when image or config
#     changed;
#   * the workflow is imported only when the workflow or credential changed;
#   * health checks use bounded retries that tolerate Academy startup delays.
#
# Modes: bootstrap | deploy | import | verify | all
set -Eeuo pipefail

MODE=""
ENVIRONMENT=""
CONFIG_FILE=""
WORKFLOW_FILE=""
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"

usage() {
  cat <<'USAGE'
Usage: n8n-remote.sh --environment <qa|prod> --mode <bootstrap|deploy|import|verify|all>
                     [--config-file <path>] [--workflow-file <path>]
USAGE
}

log() { printf '[n8n:%s] %s\n' "${ENVIRONMENT:-?}" "$*"; }
fail() { printf '[n8n:%s] ERROR: %s\n' "${ENVIRONMENT:-?}" "$*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode) MODE="${2:-}"; shift 2 ;;
    --environment) ENVIRONMENT="${2:-}"; shift 2 ;;
    --config-file) CONFIG_FILE="${2:-}"; shift 2 ;;
    --workflow-file) WORKFLOW_FILE="${2:-}"; shift 2 ;;
    -h | --help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

case "$ENVIRONMENT" in
  qa | prod) ;;
  *) echo "ERROR: --environment must be qa or prod." >&2; exit 2 ;;
esac
case "$MODE" in
  bootstrap | deploy | import | verify | all) ;;
  *) echo "ERROR: --mode must be bootstrap, deploy, import, verify or all." >&2; exit 2 ;;
esac

if [[ -n "$CONFIG_FILE" ]]; then
  [[ -f "$CONFIG_FILE" ]] || fail "config file not found: $CONFIG_FILE"
  set -a
  # shellcheck disable=SC1090
  . "$CONFIG_FILE"
  set +a
fi

# Defaults keep the script runnable even if the pushed config omits a key.
: "${N8N_ENVIRONMENT:=$ENVIRONMENT}"
: "${N8N_SSM_PREFIX:=/huellamap/$ENVIRONMENT/automation}"
: "${N8N_IMAGE:=n8nio/n8n:1.88.0}"
: "${N8N_CONTAINER_NAME:=huellamap-$ENVIRONMENT-n8n}"
: "${N8N_PROJECT_NAME:=huellamap-$ENVIRONMENT-n8n}"
: "${N8N_DATA_DIR:=/mnt/huellamap-data/n8n}"
: "${N8N_COMPOSE_DIR:=/opt/huellamap/n8n}"
: "${N8N_PORT:=5678}"
: "${N8N_HEALTH_PATH:=/healthz}"
: "${N8N_HEALTH_TIMEOUT_SECONDS:=900}"
: "${N8N_HEALTH_RETRY_INTERVAL_SECONDS:=10}"
: "${N8N_WORKFLOW_ID:=f27cc3ed279a3e43}"
: "${N8N_CREDENTIAL_ID:=6ab4332d53793b2a}"
: "${N8N_CREDENTIAL_NAME:=HuellaMap Webhook Secret}"
: "${N8N_WEBHOOK_HEADER:=X-HuellaMap-Webhook-Secret}"
: "${N8N_WEBHOOK_PATH:=/webhook/huellamap-report}"
: "${N8N_IMAGE_PULL:=true}"

[[ "$N8N_ENVIRONMENT" == "$ENVIRONMENT" ]] ||
  fail "config declares N8N_ENVIRONMENT=$N8N_ENVIRONMENT but --environment is $ENVIRONMENT"

[[ "$N8N_SSM_PREFIX" == "/huellamap/$ENVIRONMENT/automation" ]] ||
  fail "automation SSM prefix does not match the deployment environment"
[[ "$N8N_DATA_DIR" =~ ^/mnt/huellamap-data/[a-zA-Z0-9/_-]+$ ]] ||
  fail "n8n must use a directory on the persistent data mount"
for interval in "$N8N_HEALTH_TIMEOUT_SECONDS" "$N8N_HEALTH_RETRY_INTERVAL_SECONDS"; do
  [[ "$interval" =~ ^[1-9][0-9]{0,3}$ ]] || fail "invalid health check timing"
done

COMPOSE_FILE="$N8N_COMPOSE_DIR/compose.yaml"
ENV_FILE="$N8N_COMPOSE_DIR/.env"
STATE_DIR="$N8N_COMPOSE_DIR/state"

compose() {
  docker compose --project-name "$N8N_PROJECT_NAME" \
    --project-directory "$N8N_COMPOSE_DIR" --env-file "$ENV_FILE" --file "$COMPOSE_FILE" "$@"
}

require_mount() {
  mountpoint -q /mnt/huellamap-data ||
    fail "persistent data volume is not mounted at /mnt/huellamap-data"
}

require_compose() {
  command -v docker >/dev/null 2>&1 || fail "docker is not installed"
  docker compose version >/dev/null 2>&1 || fail "docker compose plugin is not available"
  [[ -f "$COMPOSE_FILE" ]] || fail "compose file not found: $COMPOSE_FILE"
  [[ -f "$ENV_FILE" ]] || fail "generated .env not found: $ENV_FILE"
}

verify_account() {
  local expected actual
  case "$ENVIRONMENT" in
    qa) expected="485209667102" ;;
    prod) expected="911352156609" ;;
  esac
  actual="$(aws sts get-caller-identity --region "$REGION" --query Account --output text 2>/dev/null || true)"
  actual="${actual//[[:space:]]/}"
  [[ "$actual" == "$expected" ]] ||
    fail "account guard failed: expected $expected for $ENVIRONMENT, got '${actual:-unknown}'"
}

fetch_secret() {
  local name="$1" value
  value="$(aws ssm get-parameter --region "$REGION" --name "$N8N_SSM_PREFIX/$name" \
    --with-decryption --query 'Parameter.Value' --output text 2>/dev/null || true)"
  [[ -n "$value" && "$value" != "None" ]] ||
    fail "missing SSM parameter $N8N_SSM_PREFIX/$name"
  printf '%s' "$value"
}

write_env_file() {
  local encryption_key webhook_secret tmp
  encryption_key="$(fetch_secret N8N_ENCRYPTION_KEY)"
  [[ "$encryption_key" =~ ^[A-Za-z0-9+/=_-]+$ ]] ||
    fail "N8N_ENCRYPTION_KEY must use the supported Base64 or URL-safe alphabet"
  if [[ -f "$ENV_FILE" ]]; then
    local existing_key
    existing_key="$(sed -n 's/^N8N_ENCRYPTION_KEY=//p' "$ENV_FILE")"
    [[ "$existing_key" == "$encryption_key" ]] ||
      fail "SSM encryption key differs from the existing deployment"
  fi
  if [[ -f "$N8N_DATA_DIR/database.sqlite" && ! -f "$N8N_DATA_DIR/config" && ! -f "$ENV_FILE" ]]; then
    fail "existing n8n database has no configuration to verify the encryption key"
  fi
  if [[ -f "$N8N_DATA_DIR/config" ]]; then
    command -v python3 >/dev/null 2>&1 || fail "python3 is required to verify the persisted key"
    python3 -c 'import json, sys; sys.exit(json.load(open(sys.argv[1])).get("encryptionKey") != sys.stdin.read().rstrip("\n"))' \
      "$N8N_DATA_DIR/config" <<<"$encryption_key" ||
      fail "SSM encryption key differs from the persistent n8n setup"
  fi
  webhook_secret="$(fetch_secret N8N_WEBHOOK_SECRET)"
  [[ "$webhook_secret" =~ ^[A-Za-z0-9+/=_-]+$ ]] ||
    fail "N8N_WEBHOOK_SECRET contains characters that are unsafe for the credential import"

  local db_password=""
  if [[ "${N8N_DB_TYPE:-sqlite}" == postgresdb ]]; then
    db_password="$(fetch_secret N8N_DB_PASSWORD)"
  fi
  local automation_password=""
  if [[ "${N8N_WEBHOOK_AUTH:-header}" == jwt ]]; then
    [[ "${N8N_DB_TYPE:-sqlite}" == postgresdb ]] || fail "the JWT workflow requires PostgreSQL"
    (( ${#webhook_secret} >= 32 )) || fail "N8N_WEBHOOK_SECRET must have 32+ characters for HS256"
    automation_password="$(fetch_secret N8N_AUTOMATION_DB_PASSWORD)"
  fi

  tmp="$ENV_FILE.tmp"
  umask 077
  : >"$tmp"
  chmod 600 "$tmp"
  {
    printf 'N8N_IMAGE=%s\n' "$N8N_IMAGE"
    printf 'N8N_CONTAINER_NAME=%s\n' "$N8N_CONTAINER_NAME"
    printf 'N8N_DATA_DIR=%s\n' "$N8N_DATA_DIR"
    printf 'N8N_PORT=%s\n' "$N8N_PORT"
    printf 'N8N_ENCRYPTION_KEY=%s\n' "$encryption_key"
    printf 'N8N_WEBHOOK_SECRET=%s\n' "$webhook_secret"
    printf 'N8N_FUNCTION_ALLOW_BUILTIN=%s\n' "${N8N_FUNCTION_ALLOW_BUILTIN:-fs}"
    printf 'N8N_RUNNERS_ENABLED=%s\n' "${N8N_RUNNERS_ENABLED:-false}"
    if [[ "${N8N_DB_TYPE:-sqlite}" == postgresdb ]]; then
      local ca="$N8N_COMPOSE_DIR/rds-ca.pem"
      curl -fsS --max-time 20 "$N8N_DB_CA_URL" -o "$ca.tmp"
      printf '%s  %s\n' "$N8N_DB_CA_SHA256" "$ca.tmp" | sha256sum -c --status ||
        fail "RDS CA bundle does not match N8N_DB_CA_SHA256"
      chmod 644 "$ca.tmp"; mv "$ca.tmp" "$ca"
      printf 'N8N_DB_TYPE=postgresdb\nN8N_DB_SSL=true\nN8N_DB_CA_FILE=%s\n' "$ca"
      printf 'N8N_EXTRA_CA_CERTS=/run/huellamap/rds-ca.pem\n'
      printf 'N8N_DB_HOST=%s\nN8N_DB_PORT=%s\nN8N_DB_NAME=%s\nN8N_DB_USER=%s\n' \
        "$N8N_DB_HOST" "$N8N_DB_PORT" "$N8N_DB_NAME" "$N8N_DB_USER"
      printf 'N8N_DB_PASSWORD=%s\n' "$db_password"
      if [[ "${N8N_WEBHOOK_AUTH:-header}" == jwt ]]; then
        printf 'N8N_AUTOMATION_DB_PASSWORD=%s\n' "$automation_password"
      fi
    fi
  } >"$tmp"
  mv "$tmp" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  log "wrote $ENV_FILE from SSM prefix $N8N_SSM_PREFIX (values not logged)"
}

wait_for_health() {
  command -v curl >/dev/null 2>&1 || fail "curl is required for health checks"
  local url="http://127.0.0.1:${N8N_PORT}${N8N_HEALTH_PATH}"
  local deadline code
  deadline=$(($(date +%s) + N8N_HEALTH_TIMEOUT_SECONDS))
  while :; do
    code="$(curl -s -o /dev/null -w '%{http_code}' -m 5 "$url" 2>/dev/null || true)"
    [[ -z "$code" ]] && code="000"
    if [[ "$code" =~ ^2[0-9][0-9]$ ]]; then
      log "health check passed (HTTP $code)"
      return 0
    fi
    if (($(date +%s) >= deadline)); then
      log "health check timed out after ${N8N_HEALTH_TIMEOUT_SECONDS}s (last HTTP $code)"
      compose ps >&2 || true
      return 1
    fi
    log "waiting for n8n health (HTTP $code)..."
    sleep "$N8N_HEALTH_RETRY_INTERVAL_SECONDS"
  done
}

do_bootstrap() {
  if [[ "$ENVIRONMENT" == "prod" && ! "$N8N_IMAGE" =~ @sha256:[a-f0-9]{64}$ ]]; then
    fail "PROD requires an immutable approved n8n image digest"
  fi
  require_mount
  command -v docker >/dev/null 2>&1 || fail "docker is not installed"
  docker compose version >/dev/null 2>&1 || fail "docker compose plugin is not available"
  mkdir -p "$N8N_COMPOSE_DIR" "$N8N_DATA_DIR" "$STATE_DIR"
  chown 1000:1000 "$N8N_DATA_DIR"
  chmod 750 "$N8N_DATA_DIR" "$STATE_DIR"
  write_env_file
  if [[ "$N8N_IMAGE" != *"@sha256:"* ]]; then
    log "WARNING: N8N_IMAGE is not pinned by digest; pin n8nio/n8n@sha256:<64 hex> before production"
  fi
  log "bootstrap complete; persistent state under $N8N_DATA_DIR is preserved"
}

do_deploy() {
  require_mount
  require_compose
  if [[ "$N8N_IMAGE_PULL" == "true" ]]; then
    log "pulling pinned n8n image..."
    compose pull n8n
  fi
  log "applying compose project (unchanged containers are not recreated)..."
  compose up -d --remove-orphans
  wait_for_health
  local cid
  cid="$(compose ps -q n8n)"
  [[ -n "$cid" ]] || fail "n8n container not found after deploy"
  log "n8n running image: $(docker inspect -f '{{.Config.Image}}' "$cid")"
}

hash_file() {
  sha256sum "$1" | awk '{print $1}'
}

do_import() {
  require_mount
  require_compose
  [[ -f "$WORKFLOW_FILE" ]] || fail "workflow file not found: $WORKFLOW_FILE"

  local cid
  cid="$(compose ps -q n8n)"
  [[ -n "$cid" ]] || fail "n8n is not running; run --mode deploy first"

  set -a
  # shellcheck disable=SC1090
  . "$ENV_FILE"
  set +a
  [[ -n "${N8N_WEBHOOK_SECRET:-}" ]] || fail "N8N_WEBHOOK_SECRET missing from $ENV_FILE"

  local workflow_hash credential_hash
  workflow_hash="$(hash_file "$WORKFLOW_FILE")"
  credential_hash="$(printf '%s|%s|%s' "${N8N_WEBHOOK_AUTH:-header}" "$N8N_WEBHOOK_SECRET" \
    "${N8N_AUTOMATION_DB_PASSWORD:-}" | sha256sum | awk '{print $1}')"

  mkdir -p "$STATE_DIR"
  local workflow_marker="$STATE_DIR/workflow.sha256"
  local credential_marker="$STATE_DIR/credential.sha256"
  if [[ -f "$workflow_marker" && "$(<"$workflow_marker")" == "$workflow_hash" &&
    -f "$credential_marker" && "$(<"$credential_marker")" == "$credential_hash" ]]; then
    log "workflow and credential unchanged; skipping import"
    return 0
  fi

  command -v python3 >/dev/null 2>&1 || fail "python3 is required for credential import"
  if [[ "${N8N_WEBHOOK_AUTH:-header}" == jwt ]]; then
    log "importing the JWT and automation database credentials..."
    printf '%s\n%s' "$N8N_WEBHOOK_SECRET" "$N8N_AUTOMATION_DB_PASSWORD" | python3 -c '
import json, sys
jwt_id, jwt_name, db_id, db_name, host, port, database, user = sys.argv[1:]
secret, password = sys.stdin.read().split("\n", 1)
json.dump([
    {"id": jwt_id, "name": jwt_name, "type": "jwtAuth",
     "data": {"keyType": "passphrase", "secret": secret, "algorithm": "HS256"}},
    {"id": db_id, "name": db_name, "type": "postgres",
     "data": {"host": host, "port": int(port), "database": database, "user": user, "password": password,
              "ssl": "require", "allowUnauthorizedCerts": False, "maxConnections": 10}},
], sys.stdout)
' "$N8N_JWT_CREDENTIAL_ID" "$N8N_JWT_CREDENTIAL_NAME" "$N8N_AUTOMATION_CREDENTIAL_ID" \
      "$N8N_AUTOMATION_CREDENTIAL_NAME" "$N8N_DB_HOST" "$N8N_DB_PORT" "$N8N_DB_NAME" "$N8N_AUTOMATION_DB_USER" |
    docker exec -i "$cid" sh -ec '
      umask 077
      file=$(mktemp)
      trap '\''rm -f "$file"'\'' EXIT
      cat >"$file"
      n8n import:credentials --input="$file" >/dev/null 2>&1
    ' || fail "n8n credential import failed"
  else
    log "importing the Header Auth credential..."
    printf '%s' "$N8N_WEBHOOK_SECRET" | python3 -c '
import json, sys
credential_id, name, header = sys.argv[1:]
json.dump([{"id": credential_id, "name": name, "type": "httpHeaderAuth",
            "data": {"name": header, "value": sys.stdin.read()}, "nodesAccess": []}], sys.stdout)
' "$N8N_CREDENTIAL_ID" "$N8N_CREDENTIAL_NAME" "$N8N_WEBHOOK_HEADER" |
      docker exec -i "$cid" sh -ec '
        umask 077
        file=$(mktemp)
        trap '\''rm -f "$file"'\'' EXIT
        cat >"$file"
        n8n import:credentials --input="$file" >/dev/null 2>&1
      ' || fail "n8n credential import failed"
  fi

  log "importing the versioned workflow..."
  docker exec -i "$cid" sh -ec '
    umask 077
    file=$(mktemp)
    trap '\''rm -f "$file"'\'' EXIT
    cat >"$file"
    n8n import:workflow --input="$file"
  ' <"$WORKFLOW_FILE"
  docker exec "$cid" n8n update:workflow --id="$N8N_WORKFLOW_ID" --active=true

  log "restarting n8n to register the activated webhook (container is not recreated)..."
  docker restart "$cid" >/dev/null
  wait_for_health

  printf '%s' "$workflow_hash" >"$workflow_marker"
  printf '%s' "$credential_hash" >"$credential_marker"
  chmod 600 "$workflow_marker" "$credential_marker"
  log "workflow import complete"
}

do_verify() {
  require_mount
  require_compose
  local cid state code attempt expected=403
  [[ "${N8N_WEBHOOK_AUTH:-header}" == jwt ]] && expected=401
  cid="$(compose ps -q n8n)"
  [[ -n "$cid" ]] || fail "n8n container is not running"
  state="$(docker inspect -f '{{.State.Status}}' "$cid")"
  [[ "$state" == "running" ]] || fail "n8n container state is '$state'"
  wait_for_health

  # The editor health endpoint can be ready before the active webhook is registered.
  for attempt in {1..15}; do
    code="$(curl -s -o /dev/null -w '%{http_code}' -m 2 -X POST \
      -H 'Content-Type: application/json' -d '{}' \
      "http://127.0.0.1:${N8N_PORT}${N8N_WEBHOOK_PATH}" 2>/dev/null || true)"
    if [[ "$code" == "$expected" ]]; then
      log "verified: container running, health OK, unauthenticated webhook rejected with HTTP $expected"
      return
    fi
    [[ "$code" == "404" || "$code" == "000" ]] || break
    [[ "$attempt" == "15" ]] || sleep 2
  done
  fail "unauthenticated webhook expected HTTP $expected but got '${code:-000}' (404 means the workflow is inactive)"
}


verify_account

case "$MODE" in
  bootstrap) do_bootstrap ;;
  deploy) do_bootstrap; do_deploy ;;
  import) do_import ;;
  verify) do_verify ;;
  all)
    do_bootstrap
    do_deploy
    do_import
    do_verify
    ;;
esac

log "mode '$MODE' completed successfully"
