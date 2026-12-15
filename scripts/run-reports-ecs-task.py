#!/usr/bin/env python3
"""Run the approved Reports image as a serialized ECS migration task."""
import argparse
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

AWS = os.environ.get("AWS_CLI", "aws")
CONTAINER = "reports"
RDS_CA_URL = "https://truststore.pki.rds.amazonaws.com/us-east-1/us-east-1-bundle.pem"
MIGRATION_SCRIPT = """set -eu
if [ -n "${REPORTS_RDS_CA_SHA256:-}" ]; then
  wget -q -O /tmp/reports-rds.pem "$RDS_CA_URL"
  printf '%s  %s\\n' "$REPORTS_RDS_CA_SHA256" /tmp/reports-rds.pem | sha256sum -c - >/dev/null
fi
exec java -jar /app/reports-service.jar
""".replace("$RDS_CA_URL", RDS_CA_URL)


def aws(*args):
    result = subprocess.run([AWS, *args, "--output", "json"], check=True,
                            capture_output=True, text=True)
    return result.stdout


def aws_json(*args):
    return json.loads(aws(*args))


def image_digest(image):
    return image.rsplit("@", 1)[-1] if "@" in image else ""


def approved_image(manifest, account, region, environment="qa"):
    if environment not in ("qa", "prod") or manifest.get("environment") != environment:
        raise ValueError("Manifest environment mismatch")
    entries = [entry for entry in manifest.get("services", [])
               if entry.get("name") == "reports-service"]
    if len(entries) != 1:
        raise ValueError("Manifest must contain exactly one reports-service")
    entry = entries[0]
    if entry.get("repository") != "huellamap/reports-service":
        raise ValueError("Unexpected Reports repository")
    digest = entry.get("digest", "")
    if not digest.startswith("sha256:") or len(digest) != 71:
        raise ValueError("Invalid Reports image digest")
    return f"{account}.dkr.ecr.{region}.amazonaws.com/{entry['repository']}@{digest}"


class ServiceMissing(ValueError):
    pass


def describe_service(cluster, service):
    result = aws_json("ecs", "describe-services", "--cluster", cluster, "--services", service)
    if result.get("failures") or len(result.get("services", [])) != 1:
        raise ServiceMissing("ECS service is missing")
    return result["services"][0]


def describe_task_definition(task_definition):
    return aws_json("ecs", "describe-task-definition",
                    "--task-definition", task_definition)["taskDefinition"]


def current_image(service):
    task = describe_task_definition(service["taskDefinition"])
    containers = [container for container in task["containerDefinitions"]
                  if container["name"] == CONTAINER]
    if len(containers) != 1:
        raise ValueError("Reports application container is missing")
    return containers[0]["image"]


def migration_environment(container):
    environment = [item for item in (container.get("environment") or [])
                   if item["name"] != "REPORTS_MIGRATE_MODE"]
    environment.append({"name": "REPORTS_MIGRATE_MODE", "value": "pending"})
    secrets = [item for item in (container.get("secrets") or [])
               if item["name"] == "REPORTS_DB_PASSWORD"]
    return environment, secrets


def task_definition_payload(task, image, mode):
    containers = [container for container in task["containerDefinitions"]
                  if container["name"] == CONTAINER]
    if len(containers) != 1:
        raise ValueError("Reports application container is missing")
    app = containers[0]
    environment, secrets = migration_environment(app)
    for item in environment:
        if item["name"] == "REPORTS_MIGRATE_MODE":
            item["value"] = mode
    for required in ("REPORTS_DB_URL", "REPORTS_DB_USER"):
        if not any(item["name"] == required and item.get("value")
                   for item in environment):
            raise ValueError(f"{required} is required for the migration task")
    payload = {
        "family": task["family"] + "-migration",
        "networkMode": task["networkMode"],
        "requiresCompatibilities": task["requiresCompatibilities"],
        "cpu": task["cpu"],
        "memory": task["memory"],
        "executionRoleArn": task["executionRoleArn"],
        "containerDefinitions": [{
            "name": CONTAINER,
            "image": image,
            "essential": True,
            "user": app.get("user", "10001:10001"),
            "entryPoint": ["/bin/sh", "-ec"],
            "command": [MIGRATION_SCRIPT],
            "environment": environment,
            "secrets": secrets,
            "logConfiguration": app.get("logConfiguration"),
        }],
    }
    for key in ("taskRoleArn", "runtimePlatform", "pidMode", "ipcMode"):
        if task.get(key):
            payload[key] = copy.deepcopy(task[key])
    if not payload["containerDefinitions"][0]["logConfiguration"]:
        payload["containerDefinitions"][0].pop("logConfiguration")
    return payload


def register_task(payload):
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False) as stream:
        json.dump(payload, stream)
        path = stream.name
    try:
        return aws_json("ecs", "register-task-definition",
                        "--cli-input-json", f"file://{path}")["taskDefinition"]["taskDefinitionArn"]
    finally:
        Path(path).unlink(missing_ok=True)


def wait_for_service(cluster, service, timeout):
    deadline = time.monotonic() + timeout
    while True:
        current = describe_service(cluster, service)
        deployments = current.get("deployments") or []
        if (current.get("pendingCount") == 0
                and current.get("runningCount") == current.get("desiredCount")
                and (current.get("desiredCount") == 0 or (
                    deployments and all(item.get("rolloutState", "COMPLETED") == "COMPLETED"
                                        for item in deployments)))):
            return current
        if time.monotonic() >= deadline:
            raise TimeoutError("ECS service did not stabilize")
        time.sleep(10)


def run_task(cluster, task_definition, network_configuration):
    args = ["ecs", "run-task", "--cluster", cluster, "--task-definition", task_definition,
            "--count", "1", "--launch-type", "FARGATE",
            "--network-configuration", json.dumps({"awsvpcConfiguration": network_configuration}),
            "--started-by", "reports-migration"]
    result = aws_json(*args)
    if result.get("failures") or len(result.get("tasks", [])) != 1:
        raise ValueError("ECS run-task failed")
    return result["tasks"][0]["taskArn"]


def wait_for_task(cluster, task_arn, timeout):
    deadline = time.monotonic() + timeout
    while True:
        result = aws_json("ecs", "describe-tasks", "--cluster", cluster, "--tasks", task_arn)
        if result.get("failures") or not result.get("tasks"):
            raise ValueError("Could not describe the migration task")
        task = result["tasks"][0]
        if task.get("lastStatus") == "STOPPED":
            return task
        if time.monotonic() >= deadline:
            raise TimeoutError("Migration task did not stop")
        time.sleep(10)


def task_exit_code(task):
    containers = [container for container in task.get("containers", [])
                  if container.get("name") == CONTAINER]
    if len(containers) != 1 or containers[0].get("exitCode") is None:
        return 1
    return containers[0]["exitCode"]


def write_output(name, value):
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(f"{name}={value}\n")


def migrate(args, manifest, image):
    try:
        service = describe_service(args.cluster, args.service)
    except ServiceMissing:
        if args.mode == "migrate" and args.bootstrap:
            write_output("reports_changed", "false")
            print("Reports service does not exist yet; bootstrap apply must create it with "
                  "desired_count=0 before a migration run.")
            return 0
        raise
    if args.bootstrap and service.get("desiredCount", 0) > 0:
        raise RuntimeError("Reports bootstrap requires desired_count=0 during migration.")
    current = current_image(service)
    changed = current != image or args.bootstrap
    if not changed:
        write_output("reports_changed", "false")
        print("Reports already runs the approved image; no migration task is required.")
        return 0
    if args.mode == "migrate":
        wait_for_service(args.cluster, args.service, args.timeout)
    task_definition = task_definition_payload(
        describe_task_definition(service["taskDefinition"]), image, args.mode)
    registered = register_task(task_definition)
    try:
        task_arn = run_task(
            args.cluster, registered, service["networkConfiguration"]["awsvpcConfiguration"])
        task = wait_for_task(args.cluster, task_arn, args.timeout)
        code = task_exit_code(task)
        print(f"Reports migration task stopped with exit code {code}.")
        if args.mode == "check-rollback" and code == 3:
            print("::error::The database schema is ahead of the rollback image; "
                  "restore the database or obtain explicit recovery approval.")
            return 3
        if args.mode == "migrate" and code == 3:
            print("::error::The database schema is ahead of the release image; "
                  "restore the database or use the approved rollback workflow.")
            return 3
        if code != 0:
            print("::error::The Reports migration task failed; ECS was not changed.")
            return 1
        write_output("reports_changed", "true")
        return 0
    finally:
        aws("ecs", "deregister-task-definition", "--task-definition", registered)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("migrate", "check-rollback"), required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--cluster", required=True)
    parser.add_argument("--service", required=True)
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--expected-account", required=True)
    parser.add_argument("--environment", choices=("qa", "prod"), default="qa")
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--bootstrap", action="store_true")
    args = parser.parse_args()
    try:
        if args.timeout < 1:
            raise ValueError("--timeout must be positive")
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        account = aws_json("sts", "get-caller-identity")["Account"]
        if account != args.expected_account:
            raise ValueError("AWS account does not match the expected deployment account")
        image = approved_image(manifest, args.expected_account, args.region, args.environment)
        print(f"Approved Reports image: {image}")
        return migrate(args, manifest, image)
    except (KeyError, OSError, RuntimeError, TypeError, ValueError, TimeoutError,
            subprocess.CalledProcessError) as error:
        print(f"Reports migration task failed: {type(error).__name__}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
