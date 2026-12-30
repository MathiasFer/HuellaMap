#!/usr/bin/env python3
"""Run the database bootstrap task of a clean QA or PROD account and wait for its result.

  terraform output -json database_bootstrap > bootstrap.json
  python3 scripts/run-database-bootstrap.py --config bootstrap.json --expected-account <id> [--restore reports=reports.dump]

Without --restore it prepares empty databases. It can be repeated. With --restore each decrypted dump is
copied to the temporary encrypted bucket (database_restore_storage = true), read by the task through an
address that expires in 15 minutes, and deleted at the end, also when the task fails. The command fails if it
cannot confirm that nothing is left. Then set database_restore_storage = false to delete the bucket. A
database that already has tables is never overwritten.
"""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import subprocess
import time

RESTORABLE = ("keycloak", "reports", "n8n", "map", "organizations", "scraper")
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
            raise SystemExit(f"Use --restore <{'|'.join(RESTORABLE)}>=<existing dump>, once per database")
        with open(path, "rb") as stream:
            if stream.read(5) != b"PGDMP":
                raise SystemExit(f"{name}: expected a decrypted pg_dump file in custom format")
            stream.seek(0)
            files[name] = (path, hashlib.file_digest(stream, "sha256").hexdigest())
    return files


def check_storage(region, bucket):
    """Refuse a bucket that is public, keeps old versions or is not encrypted with KMS."""
    public = aws(region, "s3api", "get-public-access-block", "--bucket", bucket)["PublicAccessBlockConfiguration"]
    rules = aws(region, "s3api", "get-bucket-encryption", "--bucket", bucket)["ServerSideEncryptionConfiguration"]["Rules"]
    encryption = {rule["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"] for rule in rules}
    if len(public) != 4 or not all(public.values()) or encryption != {"aws:kms"} or \
            aws(region, "s3api", "get-bucket-versioning", "--bucket", bucket).get("Status"):
        raise SystemExit("The restore bucket must be private, encrypted with KMS and without versions")


def clean(region, bucket):
    """Delete every dump and confirm it. The bucket has no other use."""
    failed = False
    try:
        aws(region, "s3", "rm", f"s3://{bucket}/", "--recursive", "--only-show-errors", raw=True)
        for upload in aws(region, "s3api", "list-multipart-uploads", "--bucket", bucket).get("Uploads", []):
            aws(region, "s3api", "abort-multipart-upload", "--bucket", bucket, "--key", upload["Key"],
                "--upload-id", upload["UploadId"])
        failed = bool(aws(region, "s3api", "list-object-versions", "--bucket", bucket).get("Versions")
                      or aws(region, "s3api", "list-multipart-uploads", "--bucket", bucket).get("Uploads"))
    except SystemExit:
        failed = True
    if failed:
        raise SystemExit(f"CLEANUP NOT CONFIRMED: delete the contents of s3://{bucket} now")
    print("Restore storage is empty")


def run(config, dumps, timeout):
    run_task(config, config["task_definition"], ("fetch", "bootstrap"), timeout,
             [{"name": "fetch", "environment": [{"name": "RESTORE_DUMPS", "value": json.dumps(dumps)}]}])


def run_task(config, task_definition, containers, timeout, overrides=()):
    """Start a one-off task and wait until every container ends without errors."""
    region = config["region"]
    family = task_definition.rsplit("/", 1)[1].rsplit(":", 1)[0]
    if aws(region, "ecs", "list-tasks", "--cluster", config["cluster"], "--family", family)["taskArns"]:
        raise SystemExit(f"The task {family} is already running")
    request = {
        "cluster": config["cluster"], "taskDefinition": task_definition, "launchType": "FARGATE", "count": 1,
        "networkConfiguration": {"awsvpcConfiguration": {
            "subnets": config["subnets"], "securityGroups": [config["security_group"]], "assignPublicIp": "ENABLED"}},
        "overrides": {"containerOverrides": list(overrides)},
    }
    started = aws(region, "ecs", "run-task", "--cli-input-json", json.dumps(request))
    if started.get("failures") or len(started.get("tasks", [])) != 1:
        raise SystemExit(f"ECS did not start the task {family}")
    task = started["tasks"][0]["taskArn"]
    try:
        wait(config, task, family, containers, timeout)
    except BaseException:
        # Also after Ctrl+C: never leave a task writing to the databases.
        aws(region, "ecs", "stop-task", "--cluster", config["cluster"], "--task", task)
        raise


def wait(config, task, family, containers, timeout):
    region = config["region"]
    deadline = time.monotonic() + timeout
    while True:
        described = aws(region, "ecs", "describe-tasks", "--cluster", config["cluster"], "--tasks", task)["tasks"]
        if described and described[0]["lastStatus"] == "STOPPED":
            codes = {container["name"]: container.get("exitCode") for container in described[0]["containers"]}
            if any(codes.get(name) != 0 for name in containers):
                raise SystemExit(f"The task {family} failed: {codes}. Read its CloudWatch log group.")
            return
        if time.monotonic() > deadline:
            raise SystemExit(f"The task {family} timed out and was stopped")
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
        raise SystemExit("A restore needs database_restore_storage = true in the clean stack")
    if files:
        check_storage(region, bucket)

    prefix = f"s3://{bucket}/{secrets.token_hex(16)}/"
    dumps = []
    try:
        for name, (path, digest) in files.items():
            aws(region, "s3", "cp", path, f"{prefix}{name}.dump", "--sse", "aws:kms", "--only-show-errors", raw=True)
            url = aws(region, "s3", "presign", f"{prefix}{name}.dump", "--expires-in", str(URL_SECONDS), raw=True)
            if "X-Amz-Signature=" not in url:
                raise SystemExit("AWS CLI version 2 is required to sign the temporary address")
            dumps.append({"name": name, "url": url, "sha256": digest})
        run(config, dumps, args.timeout)
    finally:
        if files:
            clean(region, bucket)
    print("Databases ready" + (f"; restored: {', '.join(files)}" if files else ""))


if __name__ == "__main__":
    main()
