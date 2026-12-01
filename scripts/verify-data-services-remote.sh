#!/usr/bin/env bash
set -Eeuo pipefail

MODE="${1:?mode must be data or app}"
ENVIRONMENT="${2:?environment must be qa or prod}"
shift 2

case "$ENVIRONMENT" in
    qa) EXPECTED_ACCOUNT="485209667102" ;;
    prod) EXPECTED_ACCOUNT="911352156609" ;;
    *) echo "ERROR: Invalid environment." >&2; exit 2 ;;
esac

ACTUAL_ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
if [[ "$ACTUAL_ACCOUNT" != "$EXPECTED_ACCOUNT" ]]; then
    echo "ERROR: Instance account guard failed for $ENVIRONMENT." >&2
    exit 1
fi

PROJECT_NAME="huellamap-$ENVIRONMENT-data"
COMPOSE_DIR="/opt/huellamap"

if [[ "$MODE" == "data" ]]; then
    STORAGE_TIMEOUT="${1:?storage timeout required}"
    SERVICE_TIMEOUT="${2:?service timeout required}"
    POLL_INTERVAL_SECONDS="${3:?poll interval required}"

    if [[ -f "$COMPOSE_DIR/compose.yaml" ]]; then
        COMPOSE_FILE="$COMPOSE_DIR/compose.yaml"
    elif [[ -f "$COMPOSE_DIR/docker-compose.yml" ]]; then
        COMPOSE_FILE="$COMPOSE_DIR/docker-compose.yml"
    else
        echo "ERROR: Neither compose.yaml nor docker-compose.yml exists in $COMPOSE_DIR." >&2
        exit 1
    fi
    COMPOSE=(docker compose --project-name "$PROJECT_NAME" --project-directory "$COMPOSE_DIR" --file "$COMPOSE_FILE")

    diagnostics() {
        echo "=== Safe readiness diagnostics ===" >&2
        findmnt -rn -o SOURCE,FSTYPE,UUID,TARGET --target /mnt/huellamap-data >&2 || true
        systemctl --no-pager --full status huellamap-data.service >&2 || true
        if [[ -f "$COMPOSE_FILE" ]]; then "${COMPOSE[@]}" ps >&2 || true; fi
        journalctl --no-pager -u huellamap-data.service -n 30 2>/dev/null |
            sed -E 's/(password|token|secret)([=: ]+)[^[:space:]]+/\1\2[REDACTED]/Ig' >&2 || true
    }

    wait_for_condition() {
        local label="$1"
        local timeout="$2"
        shift 2
        local deadline=$(( $(date +%s) + timeout ))
        local result
        while (( $(date +%s) < deadline )); do
            if "$@"; then
                echo "[ready] $label"
                return 0
            else
                result=$?
                if (( result == 2 )); then
                    echo "[failed] $label reported a terminal service failure." >&2
                    diagnostics
                    return 1
                fi
            fi
            sleep "$POLL_INTERVAL_SECONDS"
        done
        echo "[timeout] $label did not become ready within ${timeout}s." >&2
        diagnostics
        return 1
    }

    wait_for_condition "persistent EBS mount" "$STORAGE_TIMEOUT" mountpoint -q /mnt/huellamap-data
    findmnt -rn -o SOURCE,FSTYPE,UUID,TARGET --target /mnt/huellamap-data

    services_ready() {
        local service container state health
        if systemctl is-failed --quiet huellamap-data.service; then return 2; fi
        systemctl is-active --quiet huellamap-data.service || return 1
        for service in postgres kafka elasticsearch; do
            container="$("${COMPOSE[@]}" ps -q "$service" 2>/dev/null || true)"
            [[ -n "$container" ]] || return 1
            state="$(docker inspect --format '{{.State.Status}}' "$container" 2>/dev/null || true)"
            health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$container" 2>/dev/null || true)"
            if [[ "$state" == "exited" || "$state" == "dead" || "$health" == "unhealthy" ]]; then return 2; fi
            [[ "$state" == "running" && "$health" == "healthy" ]] || return 1
        done
    }

    wait_for_condition "systemd and all three healthy containers" "$SERVICE_TIMEOUT" services_ready
    echo "=== Service status ==="
    "${COMPOSE[@]}" ps

    set -a
    # shellcheck disable=SC1091
    source "$COMPOSE_DIR/.env"
    set +a

    echo "=== PostgreSQL databases, PostGIS, and service-role authentication ==="
    PG_CONTAINER="$("${COMPOSE[@]}" ps -q postgres)"
    docker exec "$PG_CONTAINER" pg_isready -U huellamap_admin -d postgres
    docker exec "$PG_CONTAINER" psql -v ON_ERROR_STOP=1 -U huellamap_admin -d postgres \
        -c "SELECT datname FROM pg_database WHERE datname IN ('keycloak','reports') ORDER BY datname;"
    docker exec "$PG_CONTAINER" psql -v ON_ERROR_STOP=1 -U huellamap_admin -d reports \
        -c "SELECT extname, extversion FROM pg_extension WHERE extname='postgis';"
    docker exec -e PGPASSWORD="$KEYCLOAK_DB_PASSWORD" "$PG_CONTAINER" psql -h 127.0.0.1 \
        -v ON_ERROR_STOP=1 -U keycloak -d keycloak -c "SELECT current_user;"
    docker exec -e PGPASSWORD="$REPORTS_DB_PASSWORD" "$PG_CONTAINER" psql -h 127.0.0.1 \
        -v ON_ERROR_STOP=1 -U reports -d reports -c "SELECT current_user;"

    echo "=== Kafka KRaft producer/consumer ==="
    KAFKA_CONTAINER="$("${COMPOSE[@]}" ps -q kafka)"
    TOPIC="hm21-verify-$(date +%s)-$$"
    cleanup_topic() {
        docker exec "$KAFKA_CONTAINER" /opt/kafka/bin/kafka-topics.sh \
            --bootstrap-server localhost:9092 --delete --topic "$TOPIC" >/dev/null 2>&1 || true
    }
    trap cleanup_topic EXIT
    docker exec "$KAFKA_CONTAINER" /opt/kafka/bin/kafka-broker-api-versions.sh \
        --bootstrap-server localhost:9092 >/dev/null
    docker exec "$KAFKA_CONTAINER" /opt/kafka/bin/kafka-topics.sh \
        --bootstrap-server localhost:9092 --create --topic "$TOPIC" --replication-factor 1 --partitions 1
    printf 'hm21-kafka-ok\n' | docker exec -i "$KAFKA_CONTAINER" \
        /opt/kafka/bin/kafka-console-producer.sh --bootstrap-server localhost:9092 --topic "$TOPIC"
    docker exec "$KAFKA_CONTAINER" /opt/kafka/bin/kafka-console-consumer.sh \
        --bootstrap-server localhost:9092 --topic "$TOPIC" --from-beginning --max-messages 1 --timeout-ms 10000 |
        grep -Fx 'hm21-kafka-ok'
    cleanup_topic
    trap - EXIT

    echo "=== Elasticsearch authentication ==="
    curl -fsS -u "elastic:$ELASTIC_PASSWORD" http://localhost:9200/_cluster/health >/dev/null
    SEARCH_AUTH="$(curl -fsS -u "huellamap_search:$SEARCH_PASSWORD" \
        http://localhost:9200/_security/_authenticate)"
    grep -Fq '"username":"huellamap_search"' <<<"$SEARCH_AUTH"
    echo "Elasticsearch superuser health and restricted Search Service authentication passed."

    echo "=== Container memory usage ==="
    docker stats --no-stream --format "table {{.Name}}\t{{.MemUsage}}\t{{.MemPerc}}\t{{.CPUPerc}}"
elif [[ "$MODE" == "app" ]]; then
    DATA_IP="${1:?data private IP required}"
    for port in 5432 9092 9200; do
        if ! timeout 5 bash -c "</dev/tcp/$DATA_IP/$port" >/dev/null 2>&1; then
            echo "ERROR: Application host cannot connect to $DATA_IP:$port." >&2
            exit 1
        fi
        echo "TCP $DATA_IP:$port reachable from application host."
    done
    SEARCH_PASSWORD="$(aws ssm get-parameter \
        --name "/huellamap/$ENVIRONMENT/data/elasticsearch/search-password" \
        --with-decryption --query "Parameter.Value" --output text --region us-east-1)"
    SEARCH_AUTH="$(curl -fsS -u "huellamap_search:$SEARCH_PASSWORD" \
        "http://$DATA_IP:9200/_security/_authenticate")"
    grep -Fq '"username":"huellamap_search"' <<<"$SEARCH_AUTH"
    curl -fsS -u "huellamap_search:$SEARCH_PASSWORD" \
        "http://$DATA_IP:9200/_cluster/health" >/dev/null
    echo "Authenticated restricted Search Service access passed from application host."
else
    echo "ERROR: Mode must be data or app." >&2
    exit 2
fi
