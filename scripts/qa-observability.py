#!/usr/bin/env python3
"""Prometheus and Grafana in the data host of QA, after "up" with observability on (infrastructure/observability/README.md).

  install  --account ID   send the Compose project with the current addresses of the tasks, start it and check that it receives data
  remove   --account ID   stop it and delete its data

The addresses change when a task starts again, so repeat "install" after each deployment. It changes no AWS resource and prints no secret.
"""
import argparse
import base64
import io
import json
from pathlib import Path
import re
import sys
import tarfile
import time

import clean_account

FOLDER = Path(__file__).resolve().parents[1] / "infrastructure/observability"
FILES = ("compose.yaml", "qa.yaml", "blackbox.yml", "mqtt-nginx.conf", "mqtt_metrics.py", "install.sh", "grafana")
# Service: suffix of the target group that knows its healthy tasks.
GROUPS = {"identity": "identity-ecs", "reports": "reports-api", **{name: name for name in (
    "search", "analytics", "map", "organization", "scraper", "enrichment", "deduplication")}}
TARGET = re.compile(r"\b([a-z]+)-service:(8080|9000)\b")


def render(text, addresses, host):
    """The configuration of the local project with the real addresses. Keycloak gives the token through its public address, with TLS."""
    public = text.replace("http://identity-service:8080/auth/", f"https://{host}/auth/")
    if public == text:
        raise SystemExit("prometheus.yml has no token address to replace")
    return TARGET.sub(lambda found: f"{addresses[found[1]]}:{found[2]}", public)


def expected(text):
    """Nine probes, and one series for each service with its own metrics."""
    return text.count("actuator/health/readiness]") + text.count("/health/ready]") + len(re.findall(r"job_name: \S+-native", text))


def bundle(config, count):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        def add(name, content):
            entry = tarfile.TarInfo(name)
            entry.size, entry.mode = len(content), 0o644
            archive.addfile(entry, io.BytesIO(content))
        for name in FILES:
            for path in sorted((FOLDER / name).rglob("*")) if (FOLDER / name).is_dir() else [FOLDER / name]:
                if path.is_file():
                    add(path.relative_to(FOLDER).as_posix(), path.read_bytes().replace(b"\r\n", b"\n"))
        add("prometheus.yml", config.encode())
        add("expected", str(count).encode())
    return base64.b64encode(data.getvalue()).decode()


def addresses(account):
    found = {}
    for service, suffix in GROUPS.items():
        group = account.aws("elbv2", "describe-target-groups", "--names", f"{account.names}-{suffix}")["TargetGroups"][0]["TargetGroupArn"]
        healthy = sorted(row["Target"]["Id"] for row in account.aws("elbv2", "describe-target-health", "--target-group-arn", group)[
            "TargetHealthDescriptions"] if row["TargetHealth"]["State"] == "healthy")
        if len(healthy) != 1:
            raise SystemExit(f"{service}: expected one healthy task and found {len(healthy)}. Wait until the deployment ends")
        found[service] = healthy[0]
    return found


def run(account, commands, minutes=8):
    host = account.instance("data")["InstanceId"]
    command = account.aws("ssm", "send-command", "--document-name", "AWS-RunShellScript", "--instance-ids", host, "--parameters",
                          json.dumps({"commands": commands, "executionTimeout": [str(minutes * 60)]}))["Command"]["CommandId"]
    deadline = time.monotonic() + (minutes + 1) * 60
    while True:
        time.sleep(5)
        row = account.aws("ssm", "get-command-invocation", "--command-id", command, "--instance-id", host, check=False) or {"Status": "Pending"}
        if row["Status"] not in ("Pending", "InProgress", "Delayed"):
            break
        if time.monotonic() > deadline:
            raise SystemExit("The data host did not finish")
    print(row.get("StandardOutputContent", "").strip())
    if row["Status"] != "Success":
        raise SystemExit(f"{row['Status']}: {row.get('StandardErrorContent', '')[-800:]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("operation", choices=("install", "remove"))
    parser.add_argument("--account", required=True)
    args = parser.parse_args()
    account = clean_account.Account("qa", args.account)
    account.preflight()
    if account.load().get("lifecycle") != "up":
        raise SystemExit("QA is not running")
    root = "/opt/huellamap/observability"
    if args.operation == "remove":
        return run(account, [f"/bin/bash {root}/install.sh remove"])
    if account.settings["qa"].get("observability") is not True:
        raise SystemExit("Turn on observability in clean.json and run \"up\" first. It creates the network rules and the secrets")
    text = (FOLDER / "prometheus.yml").read_text(encoding="utf-8")
    config = render(text, addresses(account), account.state["host"])
    return run(account, ["set -eu", f"rm -rf {root}", f"install -d -m 755 {root}",
                         f"echo {bundle(config, expected(text))} | base64 -d | tar -xz -C {root}", f"/bin/bash {root}/install.sh install"])


if __name__ == "__main__":
    sys.exit(main())
