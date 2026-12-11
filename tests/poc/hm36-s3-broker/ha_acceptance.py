#!/usr/bin/env python3
"""Measure owner downloads through the isolated Reports ALB during broker outages."""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("origin")
    parser.add_argument("mode", choices=("prepare", "observe"))
    parser.add_argument("--seconds", type=int, default=180)
    parser.add_argument("--requests-per-second", type=int, default=5)
    arguments = parser.parse_args()
    if not re.fullmatch(
        r"http://internal-hm36-reports-storage-pilot-[a-z0-9]+\.us-east-1\.elb\.amazonaws\.com:8080",
        arguments.origin,
    ):
        parser.error("the isolated Reports ALB origin is required")
    if not 1 <= arguments.seconds <= 240:
        parser.error("observation must be bounded to 240 seconds")
    if not 1 <= arguments.requests_per_second <= 10:
        parser.error("request rate must be between one and ten probes per second")
    if not re.fullmatch(r"https://10\.10\.[0-9.]+:8444/pilot", os.environ.get("HM36_PILOT_ISSUER", "")):
        parser.error("the isolated issuer is required")

    module_path = Path(__file__).with_name("fargate_acceptance.py")
    spec = importlib.util.spec_from_file_location("fargate_acceptance", module_path)
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    owner = probe.token("ha-owner")
    state = Path("ha-photo.json")
    if arguments.mode == "prepare":
        report, photo = probe.create(arguments.origin, owner, False, probe.picture())
        image_url = probe.photo_url(arguments.origin, report, photo)
        assert probe.request(image_url, bearer=owner)[:2] == (200, probe.picture())
        assert probe.request(image_url, bearer=probe.token("ha-nonowner"))[0] == 403
        state.write_text(json.dumps([report, photo]), encoding="utf-8")
        print("HA_SYNTHETIC_PHOTO_READY", flush=True)
        return

    image_url = probe.photo_url(arguments.origin, *json.loads(state.read_text(encoding="utf-8")))
    start = time.monotonic()
    while time.monotonic() - start < arguments.seconds:
        request_start = time.monotonic()
        try:
            status, body, _ = probe.request(image_url, bearer=owner)
            valid = status == 200 and body == probe.picture()
        except (OSError, TimeoutError):
            status, valid = 0, False
        print(json.dumps({
            "epoch": round(time.time(), 3),
            "status": status,
            "body_matches": valid,
            "ms": round((time.monotonic() - request_start) * 1000, 1),
        }), flush=True)
        time.sleep(max(0, 1 / arguments.requests_per_second - (time.monotonic() - request_start)))


if __name__ == "__main__":
    main()
