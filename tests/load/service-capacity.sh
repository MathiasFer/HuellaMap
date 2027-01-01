#!/usr/bin/env bash
# Capacity of the services with the size of their QA tasks (HM-76), on the disposable candidate stack:
#   service-capacity.sh <candidate.env>
# 50 virtual users for two minutes on each API, p95 < 500 ms and less than 1% of errors. The stack has no API Gateway, so its limit
# of 5 requests per second does not hide the service. The result says what each service can do. It is not a test of the public
# gateway (gateway-limits.js), nor of QA: the network to AWS, RDS and the load balancers are not here.
# CPUS and MEMORY are the size of the tasks (512 units and 2048 MiB). VUS and DURATION change the profile for a local trial.
set -euo pipefail
export MSYS_NO_PATHCONV=1
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && { pwd -W 2>/dev/null || pwd; })"
env_file="${1:?candidate.env}"
set -a; . "$env_file"; set +a
stack() { docker compose -p "${COMPOSE_PROJECT_NAME:-hm-candidate}" "$@"; }
get() { curl -fsS -o /dev/null --max-time 10 --cacert "$SSL_CERT_FILE" "$CANDIDATE_ORIGIN$1" 2>/dev/null; }
failed=0
k6() { # title, script, options of docker
  local title="$1" script="$2"; shift 2
  echo "### $title, ${CPUS:-0.5} vCPU"
  docker run --rm --network host -e SSL_CERT_FILE=/ca.pem -e BASE_URL="$CANDIDATE_ORIGIN" -e VUS="${VUS:-50}" -e DURATION="${DURATION:-2m}" "$@" \
    -v "$SSL_CERT_FILE:/ca.pem:ro" -v "$ROOT:/workspace:ro" -w /workspace grafana/k6:0.54.0 run --quiet "tests/load/$script" || failed=1
}

stack stop dedup-posts dedup-reports enrichment-worker >/dev/null 2>&1
for service in reports-service search-service map-service analytics-service organization-service; do
  docker update --cpus "${CPUS:-0.5}" --memory "${MEMORY:-2g}" --memory-swap "${MEMORY:-2g}" "$(stack ps -q "$service")" >/dev/null
done

# The stack starts without reports, and an empty list measures nothing.
stack exec -T postgres psql -qU reports -v ON_ERROR_STOP=1 reports <<'SQL'
INSERT INTO locality (name) VALUES ('Carga') ON CONFLICT DO NOTHING;
INSERT INTO reports (publisher_id, type, species, sex, size, age_range, colors, description, location, location_accuracy_meters,
  locality_id, valid_until, created_at)
SELECT gen_random_uuid(), 'LOST', 'DOG', 'UNKNOWN', 'Mediano', 'Adulto', '{café,blanco}', 'Reporte sintético de carga ' || n || repeat(' texto', 12),
  ST_SetSRID(ST_MakePoint(-78.5, -0.2), 4326)::geography, 50, (SELECT id FROM locality WHERE name = 'Carga'), now() + interval '20 days',
  now() - n * interval '1 minute' FROM generate_series(1, 200) n;
INSERT INTO report_images (report_id, object_key, content_type, size_bytes, public_display)
SELECT id, 'load/' || id, 'image/jpeg', 1000, true FROM reports;
ANALYZE;
SQL
until get "/api/reports"; do ((SECONDS < 300)) || { echo "::error::Reports is not ready"; exit 1; }; sleep 3; done
k6 "Reports, list of 20 with photos" reports-capacity.js
# The fixture of Analytics is the one of its Load gate: its checks refuse figures that privacy hides.
token() { python3 "$ROOT/scripts/candidate-evidence.py" token "$env_file"; }
total() {
  curl -fsS --max-time 10 --cacert "$SSL_CERT_FILE" -H @- "$CANDIDATE_ORIGIN/api/analytics/reports/summary?from=2026-01-01&to=2026-12-31" \
    <<<"Authorization: Bearer $(token)" 2>/dev/null | python3 -c 'import json,sys; print((json.load(sys.stdin)["data"] or {}).get("totalReports", 0))' 2>/dev/null || echo 0
}
node "$ROOT/services/analytics-service/scripts/load-test.mjs" --events 5000 | stack exec -T kafka /opt/kafka/bin/kafka-console-producer.sh \
  --bootstrap-server localhost:9092 --topic reports.events --property parse.key=true --property 'key.separator=|' >/dev/null
limit=$((SECONDS + 300))
until (($(total) >= 5000)); do ((SECONDS < limit)) || { echo "::error::Analytics did not project its fixture"; exit 1; }; sleep 5; done
TOKEN="$(token)"; export TOKEN
k6 "Analytics" analytics-api.js -e TOKEN
unset TOKEN
bash "$ROOT/tests/load/new-services.sh" "$env_file" || failed=1
exit "$failed"
