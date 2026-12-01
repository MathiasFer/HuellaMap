#!/usr/bin/env bash
set -euo pipefail

ENV_FILE="/opt/huellamap/.env"
if [[ ! -f "$ENV_FILE" ]]; then
    echo "[init-elasticsearch] ERROR: secret environment file is missing." >&2
    exit 1
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

for i in $(seq 1 60); do
    if curl -fsS -u "elastic:$ELASTIC_PASSWORD" http://127.0.0.1:9200/_cluster/health >/dev/null 2>&1; then
        break
    fi
    sleep 2
done

curl -fsS -u "elastic:$ELASTIC_PASSWORD" \
    -H 'Content-Type: application/json' \
    -X PUT 'http://127.0.0.1:9200/_security/role/huellamap_search' \
    --data '{"cluster":["monitor"],"indices":[{"names":["huellamap-*"],"privileges":["read","write","manage"]}],"applications":[],"run_as":[]}' >/dev/null

curl -fsS -u "elastic:$ELASTIC_PASSWORD" \
    -H 'Content-Type: application/json' \
    -X PUT 'http://127.0.0.1:9200/_security/user/huellamap_search' \
    --data "{\"password\":\"$SEARCH_PASSWORD\",\"roles\":[\"huellamap_search\"],\"full_name\":\"HuellaMap Search Service\",\"email\":\"search@local.invalid\",\"enabled\":true}" >/dev/null

echo "[init-elasticsearch] Restricted Search Service role and user are configured."
