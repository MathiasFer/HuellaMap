#!/bin/sh
# Shows the last state of the Scraper and warns when an open run stops sending heartbeats (HM-70). It only reads.
#   docker logs huellamap-mqtt-monitor              states and alerts
#   docker exec huellamap-mqtt-monitor cat /tmp/run last state
# The address, the user and the topic are in the options file of mosquitto_sub.
set -eu
limit="${HEARTBEAT_LIMIT_SECONDS:-120}" alerted=0
date +%s > /tmp/seen
mosquitto_sub -F '%t %p' | while read -r topic state; do
  date +%s > /tmp/seen
  case "$topic" in */run) printf '%s\n' "$state" > /tmp/run.next; mv /tmp/run.next /tmp/run; echo "SCRAPER_RUN $state" ;; esac
done &
reader=$!
while sleep 2; do
  # Without the connection there is no monitor. The container starts again.
  kill -0 "$reader" 2>/dev/null || { echo "SCRAPER_MONITOR_DISCONNECTED"; exit 1; }
  age=$(($(date +%s) - $(cat /tmp/seen))) open=0
  if [ -f /tmp/run ] && ! grep -q '"type":"FINISHED"' /tmp/run; then open=1; fi
  if [ "$open" = 1 ] && [ "$age" -ge "$limit" ]; then
    if [ "$alerted" = 0 ]; then echo "SCRAPER_HEARTBEAT_ALERT secondsWithoutHeartbeat=$age"; alerted=1; fi
  elif [ "$alerted" = 1 ]; then echo "SCRAPER_HEARTBEAT_RECOVERED"; alerted=0; fi
done
