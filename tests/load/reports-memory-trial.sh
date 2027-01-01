#!/usr/bin/env bash
# TEMPORARY, never merged: reports-memory-trial.sh <candidate> <limit> <close|keepalive>
set -uo pipefail
C="$1/images" limit="$2" mode="$3" T="$(mktemp -d)"; chmod 755 "$T"
export COMPOSE_PROJECT_NAME=trial CANDIDATE_ADMIN_PASSWORD=disposable-only
load() { docker load -i "$C/$1.tar" | sed -n 's/^Loaded image[^:]*: //p'; }
CANDIDATE_IDENTITY_IMAGE="$(load identity-service)"; docker build -q -t fixed-reports services/reports-service || exit 1; CANDIDATE_REPORTS_IMAGE=fixed-reports; export CANDIDATE_IDENTITY_IMAGE CANDIDATE_REPORTS_IMAGE
extra=""; [ "$mode" = keepalive ] && extra='proxy_http_version 1.1; proxy_set_header Connection "";'
echo "upstream r { server reports-service:8080; keepalive 64; } server { listen 80; location / { $extra proxy_pass http://r; } }" > "$T/front.conf"
cat > "$T/limit.yaml" <<Y
services:
  reports-service:
    mem_limit: $limit
    environment:
      JAVA_TOOL_OPTIONS: "-XX:MaxRAMPercentage=60 -XX:InitialRAMPercentage=25 -XX:+ErrorFileToStdout -XX:NativeMemoryTracking=summary -XX:+UnlockDiagnosticVMOptions -XX:+PrintNMTStatistics"
Y
docker compose -f tests/ephemeral/compose.yaml -f "$T/limit.yaml" up -d reports-service || exit 1
R=trial-reports-service-1
for _ in $(seq 1 60); do docker exec $R wget -qO- http://localhost:8080/actuator/health >/dev/null 2>&1 && break; sleep 3; done
docker run -d --name front --network trial_default -v "$T/front.conf:/etc/nginx/conf.d/default.conf:ro" nginx:1.27.3-alpine >/dev/null; sleep 3
for round in $(seq 1 8); do
  k="$(docker run --rm --network trial_default -e BASE_URL=http://front -v "$PWD:/workspace:ro" -w /workspace grafana/k6:0.54.0 run --quiet tests/load/reports-api.js 2>&1 | grep 'http_req_failed' | tr -s ' .')"
  st="$(docker inspect -f '{{.State.Running}} oom={{.State.OOMKilled}}' $R)"
  echo "TRIAL $limit $mode round=$round $st $k"
  [[ "$st" == true* ]] || break
  docker exec $R sh -c 'echo "STAT peak=$(cat /sys/fs/cgroup/memory.peak) $(grep -E "^(anon|file|kernel|slab|sock|inactive_file|pagetables) " /sys/fs/cgroup/memory.stat | tr "\n" " ") $(grep "^TCP:" /proc/net/sockstat)"'
done
docker stop -t 40 $R >/dev/null
docker logs $R 2>&1 | grep -A80 "Native Memory Tracking" | grep "Total\|reserved" | sed 's/^/NMT /' | head -24
sudo -n dmesg | grep -i "killed process" | tail -3; [[ "$st" == true* ]]
