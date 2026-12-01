#!/usr/bin/env bash
set -Eeuo pipefail

ENVIRONMENT="${1:?Usage: migrate-data-compose.sh [qa|prod] [apply|rollback] [backup-id]}"
ACTION="${2:?Usage: migrate-data-compose.sh [qa|prod] [apply|rollback] [backup-id]}"
BACKUP_ID="${3:-}"

case "$ENVIRONMENT" in
    qa) EXPECTED_ACCOUNT="485209667102" ;;
    prod) EXPECTED_ACCOUNT="911352156609" ;;
    *) echo "ERROR: Environment must be qa or prod." >&2; exit 2 ;;
esac
if [[ "$ACTION" != "apply" && "$ACTION" != "rollback" ]]; then
    echo "ERROR: Action must be apply or rollback." >&2
    exit 2
fi

ACTUAL_ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
if [[ "$ACTUAL_ACCOUNT" != "$EXPECTED_ACCOUNT" ]]; then
    echo "ERROR: Instance account guard failed for $ENVIRONMENT." >&2
    exit 1
fi

COMPOSE_DIR="/opt/huellamap"
OLD_COMPOSE="$COMPOSE_DIR/docker-compose.yml"
NEW_COMPOSE="$COMPOSE_DIR/compose.yaml"
SERVICE_FILE="/etc/systemd/system/huellamap-data.service"
BACKUP_ROOT="/var/backups/huellamap-compose"
PROJECT_NAME="huellamap-$ENVIRONMENT-data"
COMPOSE_PLUGIN="/usr/local/lib/docker/cli-plugins/docker-compose"
MIGRATION_STARTED=0
BACKUP_DIR=""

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

require_pinned_compose() {
    local actual
    actual="$(normalize_compose_version)" || {
        echo "ERROR: Unable to read Docker Compose version." >&2
        return 1
    }
    if [[ "$actual" != "2.29.7" ]]; then
        echo "ERROR: Expected Docker Compose v2.29.7; normalized version was '$actual'." >&2
        return 1
    fi
}

compose_for() {
    local file="$1"
    shift
    docker compose --project-name "$PROJECT_NAME" --project-directory "$COMPOSE_DIR" --file "$file" "$@"
}

restore_on_error() {
    local result="$1"
    if (( MIGRATION_STARTED == 1 )) && [[ -n "$BACKUP_DIR" && -d "$BACKUP_DIR" ]]; then
        echo "[migration] Failure detected; restoring configuration backup $BACKUP_ID." >&2
        cp -a "$BACKUP_DIR/docker-compose.yml" "$OLD_COMPOSE" || true
        cp -a "$BACKUP_DIR/huellamap-data.service" "$SERVICE_FILE" || true
        rm -f "$NEW_COMPOSE" "$NEW_COMPOSE.new" "$SERVICE_FILE.new"
        if [[ -x "$COMPOSE_PLUGIN" ]]; then
            ln -sfn "$COMPOSE_PLUGIN" /usr/local/bin/docker-compose
        fi
        systemctl daemon-reload || true
    fi
    exit "$result"
}
trap 'restore_on_error "$?"' ERR

if [[ "$ACTION" == "rollback" ]]; then
    if [[ ! "$BACKUP_ID" =~ ^${ENVIRONMENT}-[a-f0-9]{16}$ ]]; then
        echo "ERROR: A valid backup ID is required for rollback." >&2
        exit 2
    fi
    BACKUP_DIR="$BACKUP_ROOT/$BACKUP_ID"
    [[ -f "$BACKUP_DIR/docker-compose.yml" && -f "$BACKUP_DIR/huellamap-data.service" ]] || {
        echo "ERROR: Configuration backup $BACKUP_ID was not found." >&2
        exit 1
    }
    cp -a "$BACKUP_DIR/docker-compose.yml" "$OLD_COMPOSE"
    cp -a "$BACKUP_DIR/huellamap-data.service" "$SERVICE_FILE"
    rm -f "$NEW_COMPOSE"
    if [[ -x "$COMPOSE_PLUGIN" ]]; then
        ln -sfn "$COMPOSE_PLUGIN" /usr/local/bin/docker-compose
    fi
    systemctl daemon-reload
    systemctl is-active --quiet huellamap-data.service
    compose_for "$OLD_COMPOSE" ps
    echo "[migration] Rollback complete. Containers were not restarted."
    exit 0
fi

if [[ -f "$NEW_COMPOSE" && ! -f "$OLD_COMPOSE" ]]; then
    require_pinned_compose
    grep -Fxq "name: $PROJECT_NAME" "$NEW_COMPOSE"
    grep -Fq -- "--file /opt/huellamap/compose.yaml" "$SERVICE_FILE"
    grep -Fq -- "--project-name $PROJECT_NAME" "$SERVICE_FILE"
    compose_for "$NEW_COMPOSE" config --quiet
    systemctl is-active --quiet huellamap-data.service
    echo "[migration] Already migrated; Compose project and systemd service are valid."
    exit 0
fi

[[ -f "$OLD_COMPOSE" && -f "$SERVICE_FILE" ]] || {
    echo "ERROR: Expected current Compose file and systemd unit were not found." >&2
    exit 1
}
require_pinned_compose || exit 1
mountpoint -q /mnt/huellamap-data || {
    echo "ERROR: Persistent EBS volume is not mounted; refusing migration." >&2
    exit 1
}
systemctl is-active --quiet huellamap-data.service || {
    echo "ERROR: Data service is not active; refusing migration." >&2
    exit 1
}

for service in postgres kafka elasticsearch; do
    container="$(compose_for "$OLD_COMPOSE" ps -q "$service")"
    [[ -n "$container" ]] || {
        echo "ERROR: Expected running service $service was not found." >&2
        exit 1
    }
    status="$(docker inspect --format '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}' "$container")"
    [[ "$status" == "running healthy" ]] || {
        echo "ERROR: $service is not healthy ($status); refusing migration." >&2
        exit 1
    }
done

awk '
    /^version:[[:space:]]*/ { next }
    /^  elasticsearch:[[:space:]]*$/ { in_es=1; found_es=1 }
    /^  [[:alnum:]_-]+:[[:space:]]*$/ && $0 !~ /^  elasticsearch:/ { in_es=0 }
    in_es && /^      retries:[[:space:]]*/ { print "      retries: 12"; found_retries=1; next }
    in_es && /^      start_period:[[:space:]]*/ { print "      start_period: 180s"; found_start=1; next }
    { print }
    END { if (!found_es || !found_retries || !found_start) exit 1 }
' "$OLD_COMPOSE" > "$NEW_COMPOSE.new"

grep -Fxq "name: $PROJECT_NAME" "$NEW_COMPOSE.new"
compose_for "$OLD_COMPOSE" config --quiet
compose_for "$NEW_COMPOSE.new" config --quiet
OLD_IDS="$(compose_for "$OLD_COMPOSE" ps -q | sort)"
NEW_IDS="$(compose_for "$NEW_COMPOSE.new" ps -q | sort)"
[[ -n "$OLD_IDS" && "$OLD_IDS" == "$NEW_IDS" ]] || {
    echo "ERROR: Candidate Compose configuration does not resolve to the existing containers." >&2
    exit 1
}

cat > "$SERVICE_FILE.new" <<EOF
[Unit]
Description=HuellaMap Persistent Data Stack
After=docker.service network-online.target
Requires=docker.service network-online.target
ConditionPathIsMountPoint=/mnt/huellamap-data

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=/opt/huellamap
ExecStartPre=/opt/huellamap/fetch-secrets.sh
ExecStartPre=/usr/bin/test -d /mnt/huellamap-data/postgres
ExecStartPre=/usr/bin/test -d /mnt/huellamap-data/kafka
ExecStartPre=/usr/bin/test -d /mnt/huellamap-data/elasticsearch
ExecStart=/usr/bin/docker compose --project-name $PROJECT_NAME --project-directory /opt/huellamap --file /opt/huellamap/compose.yaml up --detach --remove-orphans --wait --wait-timeout 600
ExecStartPost=/opt/huellamap/init-elasticsearch.sh
ExecStop=/usr/bin/docker compose --project-name $PROJECT_NAME --project-directory /opt/huellamap --file /opt/huellamap/compose.yaml down
ExecReload=/usr/bin/docker compose --project-name $PROJECT_NAME --project-directory /opt/huellamap --file /opt/huellamap/compose.yaml restart
TimeoutStartSec=900

[Install]
WantedBy=multi-user.target
EOF

BACKUP_ID="$ENVIRONMENT-$(cat "$OLD_COMPOSE" "$SERVICE_FILE" | sha256sum | cut -c1-16)"
BACKUP_DIR="$BACKUP_ROOT/$BACKUP_ID"
install -d -m 700 "$BACKUP_DIR"
if [[ ! -f "$BACKUP_DIR/docker-compose.yml" ]]; then
    cp -a "$OLD_COMPOSE" "$BACKUP_DIR/docker-compose.yml"
fi
if [[ ! -f "$BACKUP_DIR/huellamap-data.service" ]]; then
    cp -a "$SERVICE_FILE" "$BACKUP_DIR/huellamap-data.service"
fi
chmod 600 "$BACKUP_DIR/docker-compose.yml" "$BACKUP_DIR/huellamap-data.service"

MIGRATION_STARTED=1
mv "$NEW_COMPOSE.new" "$NEW_COMPOSE"
mv "$SERVICE_FILE.new" "$SERVICE_FILE"
systemctl daemon-reload
systemctl is-active --quiet huellamap-data.service
NEW_IDS_AFTER="$(compose_for "$NEW_COMPOSE" ps -q | sort)"
if [[ "$NEW_IDS_AFTER" != "$OLD_IDS" ]]; then
    echo "ERROR: Container identity changed during configuration migration." >&2
    restore_on_error 1
fi
rm "$OLD_COMPOSE"
if [[ -L /usr/local/bin/docker-compose ]] && [[ "$(readlink -f /usr/local/bin/docker-compose)" == "$(readlink -f "$COMPOSE_PLUGIN")" ]]; then
    rm /usr/local/bin/docker-compose
fi
MIGRATION_STARTED=0

echo "[migration] Compose migration complete; no containers were started, stopped, or recreated."
echo "[migration] Backup ID: $BACKUP_ID"
