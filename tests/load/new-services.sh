#!/usr/bin/env bash
# Load of the new services on the disposable candidate stack (HM-58), after the Analytics profile:
#   new-services.sh <candidate.env>
# The APIs run with 50 virtual users for two minutes (p95 < 500 ms), over 5000 reports (report-events.py). The services without
# a public API run the 50 posts of a complete collection. VUS and DURATION change the profile for a local trial.
set -euo pipefail
export MSYS_NO_PATHCONV=1
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && { pwd -W 2>/dev/null || pwd; })"
set -a; . "${1:?candidate.env}"; set +a
stack() { docker compose -p "${COMPOSE_PROJECT_NAME:-hm-candidate}" "$@"; }
# Only what these measurements use. The post pipeline starts later.
stack stop dedup-posts dedup-reports enrichment-worker >/dev/null 2>&1
stack start postgres elasticsearch s3mock rabbitmq mongo dedup-db pooler geocoder >/dev/null 2>&1
stack start analytics-service reports-service search-service map-service organization-service enrichment-service deduplication-service scraper-service >/dev/null 2>&1
# A container that starts again can have another address. nginx reads the names only once, and does not start if one is missing.
stack restart gateway >/dev/null 2>&1
# Analytics is measured alone, before. The Scraper has no public load: nginx only needs its name.
until curl -fsS --max-time 5 --cacert "$SSL_CERT_FILE" "$CANDIDATE_ORIGIN/" >/dev/null 2>&1; do
  if ((SECONDS > 300)); then echo "::error::The gateway did not start"; stack logs --tail 5 gateway; exit 1; fi
  sleep 2
done
stack stop analytics-service scraper-service >/dev/null 2>&1

# answers <what> <seconds> <command>
answers() {
  local what="$1" limit=$((SECONDS + $2)); shift 2
  until "$@"; do if ((SECONDS > limit)); then echo "::error::$what is not ready"; exit 1; fi; sleep 3; done
}
get() { curl -fsS --max-time 10 --cacert "$SSL_CERT_FILE" "$CANDIDATE_ORIGIN$1" 2>/dev/null; }
answers "Search" 240 get "/api/search/reports?size=1" >/dev/null
before="$(get "/api/search/reports?size=1" | python3 -c 'import json,sys; print(json.load(sys.stdin)["totalElements"])')"
projected() { [[ "$(get "/api/search/reports?size=1" | python3 -c 'import json,sys; print(json.load(sys.stdin)["totalElements"] >= int(sys.argv[1]) + 5000)' "$before" 2>/dev/null)" == True* ]]; }
drained() {
  stack exec -T kafka /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server localhost:9092 --describe --group map-service --group search-service 2>/dev/null |
    awk '$1 ~ /-service$/ { seen[$1] = 1; if ($6 != "0") busy = 1 } END { exit !(seen["map-service"] && seen["search-service"] && !busy) }'
}
python3 "$ROOT/tests/load/report-events.py" 5000 | stack exec -T kafka /opt/kafka/bin/kafka-console-producer.sh \
  --bootstrap-server localhost:9092 --topic reports.events --property parse.key=true --property 'key.separator=|' >/dev/null
answers "Search with the 5000 reports" 300 projected
answers "The map projection" 300 drained
answers "The map" 60 get "/api/map/reports?west=-78.52&south=-0.23&east=-78.48&north=-0.18&zoom=13" >/dev/null

k6() {
  echo "### $1"
  docker run --rm --network host -e SSL_CERT_FILE=/ca.pem -e BASE_URL="$CANDIDATE_ORIGIN" -e TOKEN -e ORGANIZATION_ID \
    -e VUS="${VUS:-50}" -e DURATION="${DURATION:-2m}" -v "$SSL_CERT_FILE:/ca.pem:ro" -v "$ROOT:/workspace:ro" -w /workspace \
    grafana/k6:0.54.0 run --quiet "tests/load/$1"
}
k6 search-api.js
k6 map-api.js
ORGANIZATION_ID="$(python3 "$ROOT/tests/e2e/test_integrated_services_e2e.py" --organization | tail -1)"; export ORGANIZATION_ID
TOKEN="$(python3 "$ROOT/scripts/candidate-evidence.py" token "$1" organization)"; export TOKEN
k6 organization-api.js
unset TOKEN

echo "### Post pipeline"
stack start enrichment-worker dedup-posts >/dev/null 2>&1
python3 "$ROOT/tests/e2e/test_integrated_services_e2e.py" --burst
