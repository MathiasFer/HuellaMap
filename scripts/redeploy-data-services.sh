#!/usr/bin/env bash
set -euo pipefail

# This script runs on the dedicated data instance to redeploy or refresh data services.
# It can be triggered locally on the host or remotely via AWS Systems Manager Run Command.

ENVIRONMENT="${1:-}"
if [[ "$ENVIRONMENT" != "qa" && "$ENVIRONMENT" != "prod" ]]; then
    echo "Usage: $0 [qa|prod]" >&2
    exit 2
fi

COMPOSE_DIR="/opt/huellamap"
COMPOSE_FILE="$COMPOSE_DIR/compose.yaml"
PROJECT_NAME="huellamap-$ENVIRONMENT-data"
FETCH_SECRETS="$COMPOSE_DIR/fetch-secrets.sh"

normalize_compose_version() {
    local raw
    raw="$(docker compose version 2>/dev/null)" || return 1
    printf '%s\n' "$raw" |
        tr -d '\r' |
        sed -E \
            -e 's/^[[:space:]]*Docker Compose version[[:space:]]*//' \
            -e 's/^[[:space:]]*v[[:space:]]*//' \
            -e 's/^[[:space:]]+//' \
            -e 's/[[:space:]]+$//'
}

echo "======================================================================"
echo "[redeploy] HuellaMap Data Services Refresh Starting: $(date -u)"
echo "======================================================================"

if [[ ! -d "$COMPOSE_DIR" || ! -f "$COMPOSE_FILE" ]]; then
    echo "[redeploy] ERROR: Directory $COMPOSE_DIR or $COMPOSE_FILE does not exist." >&2
    exit 1
fi
if ! mountpoint -q /mnt/huellamap-data; then
    echo "[redeploy] ERROR: Persistent data volume is not mounted; refusing to start containers." >&2
    exit 1
fi

# 1. Refresh secrets from SSM Parameter Store
if [[ -f "$FETCH_SECRETS" ]]; then
    echo "[redeploy] Refreshing secrets from SSM Parameter Store..."
    "$FETCH_SECRETS"
fi

COMPOSE_VERSION="$(normalize_compose_version || true)"
if [[ "$COMPOSE_VERSION" != "2.29.7" ]]; then
    echo "[redeploy] ERROR: Expected Docker Compose v2.29.7; normalized version was '$COMPOSE_VERSION'." >&2
    exit 1
fi

COMPOSE=(docker compose --project-name "$PROJECT_NAME" --project-directory "$COMPOSE_DIR" --file "$COMPOSE_FILE")

# 2. Pull and update the explicitly named project.
echo "[redeploy] Pulling and restarting Docker Compose services..."
"${COMPOSE[@]}" pull --quiet
"${COMPOSE[@]}" up --detach --remove-orphans --wait --wait-timeout 600

if [[ -x /opt/huellamap/init-elasticsearch.sh ]]; then
    /opt/huellamap/init-elasticsearch.sh
fi

# 3. Check health status
echo "[redeploy] Waiting for containers to become healthy..."
sleep 10
"${COMPOSE[@]}" ps

echo "======================================================================"
echo "[redeploy] Data services refresh completed: $(date -u)"
echo "======================================================================"
