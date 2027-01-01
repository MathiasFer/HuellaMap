#!/usr/bin/env bash
# TEMPORARY, never merged: latency of each endpoint with the CPU of one Fargate task.
set -euo pipefail
set -a; . "$1"; set +a
P=hm-candidate
id() { docker compose -p $P ps -q "$1"; }
pg() { docker exec -i "$(id postgres)" psql -qAtU reports reports "$@"; }
out() { tee -a "$GITHUB_STEP_SUMMARY"; }
docker compose -p $P stop dedup-posts dedup-reports enrichment-worker enrichment-service deduplication-service scraper-service organization-service >/dev/null 2>&1
pg <<'SQL'
INSERT INTO locality (name) VALUES ('Carga') ON CONFLICT DO NOTHING;
INSERT INTO reports (publisher_id, type, species, sex, size, age_range, colors, description, location, location_accuracy_meters, locality_id, valid_until, created_at)
SELECT gen_random_uuid(), 'LOST', 'DOG', 'UNKNOWN', 'Mediano', 'Adulto', '{café,blanco}', 'Reporte sintético de carga ' || n || repeat(' texto', 12),
  ST_SetSRID(ST_MakePoint(-78.5, -0.2), 4326)::geography, 50, (SELECT id FROM locality WHERE name = 'Carga'), now() + interval '20 days', now() - n * interval '1 minute'
FROM generate_series(1, 200) n;
INSERT INTO report_images (report_id, object_key, content_type, size_bytes, public_display) SELECT id, 'load/' || id, 'image/jpeg', 1000, true FROM reports;
ANALYZE;
SQL
REPORT="$(pg -c 'SELECT report_id FROM report_images LIMIT 1')"; IMAGE="$(pg -c "SELECT id FROM report_images WHERE report_id = '$REPORT'")"
python3 tests/load/report-events.py 2000 | docker exec -i "$(id kafka)" /opt/kafka/bin/kafka-console-producer.sh --bootstrap-server localhost:9092 \
  --topic reports.events --property parse.key=true --property 'key.separator=|' >/dev/null
sleep 45
get() { curl -fsS -o /dev/null --max-time 10 --cacert "$SSL_CERT_FILE" "$CANDIDATE_ORIGIN$1" 2>/dev/null; }
limit() { # cpus, services
  local cpus="$1" s; shift
  for s in "$@"; do docker update --cpus "$cpus" --memory 2g --memory-swap 2g "$(id "$s")" >/dev/null; docker restart "$(id "$s")" >/dev/null; done
  docker restart "$(id gateway)" >/dev/null
  ready
}
ready() { local p; for p in "/api/reports" "/api/search/reports?size=1" "/api/map/density?west=-82&south=-6&east=-74&north=2&zoom=5" "/auth/realms/huellamap"; do
  for _ in $(seq 1 100); do get "$p" && break; sleep 3; done; get "$p" || { echo "not ready $p"; docker compose -p $P logs --tail 30 gateway; exit 1; }; done; }
k6() { # name target vus pace duration
  docker run --rm --network host -e SSL_CERT_FILE=/ca.pem -e BASE_URL="$CANDIDATE_ORIGIN" -e NAME="$1" -e TARGET="$2" -e VUS="$3" -e PACE="$4" -e DURATION="${5:-30s}" -e TOKEN \
    -v "$SSL_CERT_FILE:/ca.pem:ro" -v "$PWD:/w:ro" -w /w grafana/k6:0.54.0 run --quiet tests/load/trial.js 2>/dev/null; }
warm() { k6 warm "$1" 10 0 25s >/dev/null; }
LIST="/api/reports?page=0&size=20"
title() { printf '\n### %s\n| Endpoint | Users | Pause | Requests | Per second | Median ms | p95 ms | KiB | Failed |\n|---|---|---|---|---|---|---|---|---|\n' "$1" | out; }
queries() { # how many database transactions one request needs
  local a b; a="$(pg -c "SELECT xact_commit FROM pg_stat_database WHERE datname='reports'")"; for _ in $(seq 1 50); do get "$LIST"; done; sleep 12
  b="$(pg -c "SELECT xact_commit FROM pg_stat_database WHERE datname='reports'")"; echo "Database queries for each list request: about $(((b - a) / 50))" | out; }

limit 0.5 reports-service search-service map-service analytics-service identity-service
title "0.5 vCPU for each service"
warm "$LIST"; k6 "Reports list" "$LIST" 20 0 60s | out
k6 "Reports list" "$LIST" 20 1 | out; k6 "Reports list" "$LIST" 50 1 | out
warm "/api/reports/$REPORT"; k6 "Report detail" "/api/reports/$REPORT" 20 0 | out
warm "/api/reports/$REPORT/images/$IMAGE/public-url"; k6 "Photo address" "/api/reports/$REPORT/images/$IMAGE/public-url" 20 0 | out
warm "/api/search/reports?size=20"; k6 "Search list" "/api/search/reports?page=0&size=20" 20 0 | out
k6 "Search text" "/api/search/reports?q=reporte&page=0&size=20" 20 0 | out
warm "/api/map/density?west=-82&south=-6&east=-74&north=2&zoom=5"; k6 "Map density" "/api/map/density?west=-82&south=-6&east=-74&north=2&zoom=5" 20 0 | out
k6 "Map reports" "/api/map/reports?west=-78.52&south=-0.23&east=-78.48&north=-0.18&zoom=13" 20 0 | out
export TOKEN="$(python3 scripts/candidate-evidence.py token "$1")"; warm "/api/analytics/reports/summary"; k6 "Analytics summary" "/api/analytics/reports/summary" 20 0 | out; unset TOKEN
k6 "Identity discovery" "/auth/realms/huellamap/.well-known/openid-configuration" 20 0 | out
queries

limit 1 reports-service; title "Reports with 1 vCPU"; warm "$LIST"; k6 "Reports list" "$LIST" 20 0 60s | out

docker build -q -t trial/reports services/reports-service >/dev/null
old="$(id reports-service)"; docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$old" | grep -v '^$' > /tmp/reports.env
net="$(docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}}{{end}}' "$old")"; docker stop "$old" >/dev/null
docker run -d --name patched --network "$net" --network-alias reports-service --env-file /tmp/reports.env --cpus 0.5 --memory 2g trial/reports >/dev/null
docker restart "$(id gateway)" >/dev/null; ready
title "0.5 vCPU, photos of the page in one query"; warm "$LIST"; k6 "Reports list" "$LIST" 20 0 60s | out; k6 "Reports list" "$LIST" 50 1 | out
queries
rm -f /tmp/reports.env
