"""Read the existing MQTT monitor's state. This does not subscribe to MQTT."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import time

COUNTS = {"postsFound": "posts_found", "postsStored": "posts_stored", "failures": "failures"}


def metrics(state, seen, now, limit):
    kind = state.get("type")
    if kind not in {"STARTED", "PROGRESS", "FINISHED"}:
        raise ValueError("Unexpected scraper state type")
    age = max(0, now - seen)
    running = int(kind != "FINISHED")
    gauges = {"run_active": running, "heartbeat_age_seconds": age, "heartbeat_alert": int(running and age >= limit)}
    for field, metric in COUNTS.items():
        value = state.get(field)
        if type(value) is not int or not 0 <= value <= 2**53:
            raise ValueError("Invalid scraper count")
        gauges[metric] = value
    return "".join(f"scraper_mqtt_{name} {value}\n" for name, value in gauges.items())


def monitor_file(container, name):
    result = subprocess.run(
        ["docker", "exec", container, "cat", f"/tmp/{name}"],
        check=True, capture_output=True, timeout=5,
    )
    return result.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--container", default="huellamap-mqtt-monitor")
    parser.add_argument("--heartbeat-limit", type=int, default=120)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]+", args.container) or args.heartbeat_limit <= 0:
        parser.error("An existing monitor name and a positive heartbeat limit are required.")
    args.directory.mkdir(parents=True, exist_ok=True)
    endpoint = args.directory / "metrics"
    pending = args.directory / "metrics.next"
    try:
        while True:
            try:
                state = json.loads(monitor_file(args.container, "run"))
                seen = int(monitor_file(args.container, "seen"))
                pending.write_bytes(metrics(state, seen, int(time.time()), args.heartbeat_limit).encode("ascii"))
                pending.replace(endpoint)
            except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
                endpoint.unlink(missing_ok=True)
            time.sleep(5)
    finally:
        endpoint.unlink(missing_ok=True)
        pending.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
