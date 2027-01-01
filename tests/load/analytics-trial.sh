#!/usr/bin/env bash
# TEMPORARY, never merged: why the p95 of Analytics is high with 0.5 vCPU.
set -euo pipefail
E="$1"; set -a; . "$1"; set +a
id() { docker compose -p hm-candidate ps -q "$1"; }
docker compose -p hm-candidate stop dedup-posts dedup-reports enrichment-worker >/dev/null 2>&1
S="$(id analytics-service)"
token() { python3 scripts/candidate-evidence.py token "$E"; }
size() { docker update --cpus "$1" --memory 2g --memory-swap 2g "$S" >/dev/null; }
restart() { docker restart "$S" >/dev/null; docker restart "$(id gateway)" >/dev/null; for _ in $(seq 1 100); do
  curl -fsS -o /dev/null --max-time 10 --cacert "$SSL_CERT_FILE" -H "Authorization: Bearer $(token)" "$CANDIDATE_ORIGIN/api/analytics/reports/summary?from=2026-01-01&to=2026-12-31" 2>/dev/null && return; sleep 3; done; exit 1; }
cpu() { cat "/sys/fs/cgroup/system.slice/docker-$(docker inspect -f '{{.Id}}' "$S").scope/cpu.stat" | grep -E "usage_usec|nr_throttled|throttled_usec" | tr '\n' ' '; }
run() { echo "cpu before $(cpu)"; docker run --rm --network host -e SSL_CERT_FILE=/ca.pem -e BASE_URL="$CANDIDATE_ORIGIN" -e NAME="$1" -e SECONDS="$2" -e ONLY="${3:-}" -e TOKEN="$(token)" \
  -v "$SSL_CERT_FILE:/ca.pem:ro" -v "$PWD:/w:ro" grafana/k6:0.54.0 run --quiet /w/tests/load/analytics-trial.js 2>/dev/null || :; echo "cpu after $(cpu)"; docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}' | sort -k2 -t' ' -r | head -4; }
size 0.5
node services/analytics-service/scripts/load-test.mjs --events 5000 | docker exec -i "$(id kafka)" /opt/kafka/bin/kafka-console-producer.sh --bootstrap-server localhost:9092 \
  --topic reports.events --property parse.key=true --property 'key.separator=|' >/dev/null
sleep 90
echo "| Run | Group | Requests | Median | p90 | p95 | Max |"
restart; run "0.5 cold" 120
run "0.5 warm" 120
for e in dashboard summary distribution trend; do run "0.5 warm only" 40 $e; done
size 1; restart; run "1.0 cold" 120; run "1.0 warm" 60
echo "--- queries"
DB="$(docker compose -p hm-candidate ps --services | grep -E 'projection|postgres' | tr '\n' ' ')"; echo "$DB"
docker exec "$S" sh -c 'java -version 2>&1 | head -1; cat /proc/1/cmdline | tr "\0" " " | cut -c1-400'
