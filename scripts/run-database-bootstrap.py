#!/usr/bin/env python3
"""Run the database bootstrap task of a clean QA or PROD account and wait for its result.

  terraform output -json database_bootstrap > bootstrap.json
  python3 scripts/run-database-bootstrap.py --config bootstrap.json --expected-account <id> [--restore reports=reports.dump]

Without --restore it prepares empty databases. It can be repeated. With --restore each decrypted dump is
copied to the private photo bucket, read by the task through an address that expires in 15 minutes, and
deleted at the end, also when the task fails. A database that already has tables is never overwritten.
"""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import subprocess
import time

RESTORABLE = ("keycloak", "reports", "n8n")
URL_SECONDS = 900


def aws(region, *args, raw=False):
    output = "text" if raw else "json"
    result = subprocess.run(["aws", "--region", region, "--output", output, *args],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        raise SystemExit(f"AWS operation failed: {args[0]} {args[1]}")
    return result.stdout.strip() if raw else json.loads(result.stdout or "{}")


def restore_files(values):
    files = {}
    for value in values:
        name, _, path = value.partition("=")
        if name not in RESTORABLE or name in files or not Path(path).is_file():
            raise SystemExit("Use --restore <keycloak|reports|n8n>=<existing dump>, once per database")
        with open(path, "rb") as stream:
            if stream.read(5) != b"PGDMP":
                raise SystemExit(f"{name}: expected a decrypted pg_dump file in custom format")
            stream.seek(0)
            files[name] = (path, hashlib.file_digest(stream, "sha256").hexdigest())
    return files


def run(config, dumps, timeout):
    region = config["region"]
    family = config["task_definition"].rsplit("/", 1)[1].rsplit(":", 1)[0]
    if aws(region, "ecs", "list-tasks", "--cluster", config["cluster"], "--family", family)["taskArns"]:
        raise SystemExit("A database bootstrap task is already running")
    request = {
        "cluster": config["cluster"], "taskDefinition": config["task_definition"], "launchType": "FARGATE", "count": 1,
        "networkConfiguration": {"awsvpcConfiguration": {
            "subnets": config["subnets"], "securityGroups": [config["security_group"]], "assignPublicIp": "ENABLED"}},
        "overrides": {"containerOverrides": [
            {"name": "fetch", "environment": [{"name": "RESTORE_DUMPS", "value": json.dumps(dumps)}]}]},
    }
    started = aws(region, "ecs", "run-task", "--cli-input-json", json.dumps(request))
    if started.get("failures") or len(started.get("tasks", [])) != 1:
        raise SystemExit("ECS did not start the database bootstrap task")
    task = started["tasks"][0]["taskArn"]
    deadline = time.monotonic() + timeout
    while True:
        described = aws(region, "ecs", "describe-tasks", "--cluster", config["cluster"], "--tasks", task)["tasks"]
        if described and described[0]["lastStatus"] == "STOPPED":
            codes = {container["name"]: container.get("exitCode") for container in described[0]["containers"]}
            if codes != {"fetch": 0, "bootstrap": 0}:
                raise SystemExit(f"Database bootstrap failed: {codes}. Read the log group /ecs/{family}.")
            return
        if time.monotonic() > deadline:
            aws(region, "ecs", "stop-task", "--cluster", config["cluster"], "--task", task)
            raise SystemExit("Database bootstrap timed out and was stopped")
        time.sleep(10)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--expected-account", required=True)
    parser.add_argument("--restore", action="append", default=[], metavar="DATABASE=DUMP")
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args(argv)

    config = json.loads(args.config.read_text(encoding="utf-8"))
    files = restore_files(args.restore)
    region = config["region"]
    if args.expected_account != config["account"] or \
            aws(region, "sts", "get-caller-identity")["Account"] != args.expected_account:
        raise SystemExit("The active credentials do not belong to the expected account")
    bucket = config["transfer_bucket"]
    if files and not bucket:
        raise SystemExit("A restore needs the photo bucket of the clean stack")
    if files and aws(region, "s3api", "get-bucket-versioning", "--bucket", bucket).get("Status"):
        raise SystemExit("The bucket keeps old versions, so the dumps could not be deleted")

    prefix = f"s3://{bucket}/database-bootstrap/{secrets.token_hex(16)}/"
    dumps = []
    try:
        for name, (path, digest) in files.items():
            aws(region, "s3", "cp", path, f"{prefix}{name}.dump", "--sse", "AES256", "--only-show-errors", raw=True)
            url = aws(region, "s3", "presign", f"{prefix}{name}.dump", "--expires-in", str(URL_SECONDS), raw=True)
            dumps.append({"name": name, "url": url, "sha256": digest})
        run(config, dumps, args.timeout)
    finally:
        if files:
            aws(region, "s3", "rm", prefix, "--recursive", "--only-show-errors", raw=True)
    print("Databases ready" + (f"; restored: {', '.join(files)}" if files else ""))


if __name__ == "__main__":
    main()
