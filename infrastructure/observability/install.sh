#!/bin/bash
# Runs in the data host of QA. scripts/qa-observability.py sends it with the rest of this folder. It prints no secret.
#   install.sh install    start or update Prometheus, Grafana and the probes, and check that they receive data
#   install.sh remove     stop them and delete their data
set -euo pipefail
root=/opt/huellamap/observability private=/opt/huellamap/observability-private unit=huellamap-mqtt-metrics
region="${AWS_REGION:-us-east-1}" needed_mb=1024 prometheus=http://172.30.248.3:9090
export OBS_GRAFANA_PASSWORD_FILE="$private/grafana-password" OBS_CLIENT_SECRET_FILE="$private/client-secret" OBS_MQTT_METRICS_DIR="$private/mqtt"
compose() { docker compose --project-name huellamap-observability -f "$root/compose.yaml" -f "$root/qa.yaml" --profile mqtt "$@"; }
available() { awk '/^MemAvailable/ {print int($2 / 1024)}' /proc/meminfo; }

remove() {
  systemctl stop "$unit" 2>/dev/null || :
  compose down --volumes --remove-orphans
  rm -rf "$private"
}

case "${1:-}" in
  remove) remove; echo "Removed"; exit 0 ;;
  install) ;;
  *) echo "Use install or remove" >&2; exit 2 ;;
esac

if [ "$(available)" -lt "$needed_mb" ]; then
  echo "Only $(available) MB are available and $needed_mb are needed. Nothing was started" >&2
  exit 1
fi
install -d -m 700 "$private"
install -d -m 755 "$private/mqtt"
for name in grafana-password client-secret; do
  # Without a final line break. The folder is private, and the containers run as other users.
  value="$(aws ssm get-parameter --region "$region" --name "/huellamap/qa/observability/$name" --with-decryption --query Parameter.Value --output text)"
  [ -n "$value" ]
  printf %s "$value" > "$private/$name"
  chmod 444 "$private/$name"
done
unset value
systemctl stop "$unit" 2>/dev/null || :
systemctl reset-failed "$unit" 2>/dev/null || :
systemd-run --quiet --unit "$unit" --property Restart=always --property RestartSec=10 \
  /usr/bin/python3 "$root/mqtt_metrics.py" "$private/mqtt"
compose up --detach --remove-orphans --force-recreate --quiet-pull

# The services export their metrics every 30 seconds, and Grafana prepares its database the first time.
expected="$(cat "$root/expected")" found=
for _ in $(seq 1 20); do
  sleep 10
  found="$(curl -fsS --max-time 5 --get "$prometheus/api/v1/query" --data-urlencode 'query=up{job=~".*-native"} == 1 or probe_success == 1' |
    python3 -c 'import json, sys; print(len(json.load(sys.stdin)["data"]["result"]))' || :)"
  [ "$found" = "$expected" ] && break
done
code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:3000/api/search || :)"
echo "TARGETS ${found:-0} of $expected"
echo "GRAFANA anonymous request $code"
echo "MEMORY $(available) MB available"
if [ "$found" != "$expected" ] || [ "$code" != 401 ] || [ "$(available)" -lt "$needed_mb" ]; then
  # The applications need the memory more than the dashboards.
  if [ "$(available)" -lt "$needed_mb" ]; then remove; echo "Removed, because of the memory" >&2; fi
  exit 1
fi
echo "Prometheus and Grafana are ready"
