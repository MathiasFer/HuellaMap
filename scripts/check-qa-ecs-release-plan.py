"""Allow only exact QA image rollouts through the canonical Terraform stack."""
import argparse
import json
from pathlib import Path
import re
import sys

ACCOUNT = "485209667102"
REGISTRY = f"{ACCOUNT}.dkr.ecr.us-east-1.amazonaws.com"
BINDINGS = {
    "identity-service": (
        'aws_ecs_task_definition.qa_identity["live"]',
        'aws_ecs_service.qa_identity["live"]', "identity",
    ),
    "reports-service": (
        "module.reports_ecs_intermediary[0].aws_ecs_task_definition.this",
        "module.reports_ecs_intermediary[0].aws_ecs_service.this", "reports",
    ),
}
TASK_METADATA = {"arn", "arn_without_revision", "id", "revision", "tags_all"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def images(manifest):
    require(manifest.get("environment") == "qa", "Expected a QA manifest")
    entries = manifest["services"]
    require(isinstance(entries, list) and len(entries) == len(BINDINGS), "Expected both live QA services")
    result = {}
    for entry in entries:
        service, digest = entry["name"], entry["digest"]
        require(service in BINDINGS and service not in result, "Unexpected or duplicate QA service")
        require(entry["repository"] == f"huellamap/{service}", "Unexpected ECR repository")
        require(re.fullmatch(r"sha256:[0-9a-f]{64}", digest), "Invalid ECR image digest")
        result[service] = f"{REGISTRY}/{entry['repository']}@{digest}"
    return result


def container_settings(entries):
    provider_empty_lists = {"environment", "portMappings", "systemControls", "volumesFrom"}
    return [{key: value for key, value in entry.items()
             if key not in provider_empty_lists or value != []} for entry in entries]


def validate(plan, manifest):
    require(plan.get("complete") is True and not plan.get("errored"), "Incomplete Terraform plan")
    expected = images(manifest)
    managed = {row["address"]: row["change"] for row in plan["resource_changes"] if row["mode"] == "managed"}
    allowed = set()
    for service, (task, ecs, container) in BINDINGS.items():
        require(task in managed and ecs in managed, f"Missing canonical resources for {service}")
        change = managed[task]
        after = change["after"]
        containers = json.loads(after["container_definitions"])
        before = json.loads(change["before"]["container_definitions"])
        old = next((entry for entry in before if entry["name"] == container), None)
        require(old is not None, f"Missing previous application container for {service}")
        application = [entry for entry in containers if entry["name"] == container]
        require(len(application) == 1 and application[0]["image"] == expected[service],
                f"Canonical inputs do not match the manifest for {service}")
        if old["image"] == expected[service]:
            require(change["actions"] == ["no-op"] and managed[ecs]["actions"] == ["no-op"],
                    f"Unexpected change to unaffected {service}")
            continue
        require(old["image"].startswith(f"{REGISTRY}/huellamap/{service}@sha256:"), "Invalid previous image")
        old["image"] = expected[service]
        require(container_settings(before) == container_settings(containers), f"Unexpected container configuration change for {service}")
        require(change["actions"] == ["create", "delete"], f"Expected a new task revision for {service}")
        check_fields(change, TASK_METADATA | {"container_definitions"}, task)
        service_change = managed[ecs]
        require(service_change["actions"] == ["update"], f"Expected ECS service update for {service}")
        require(service_change.get("after_unknown", {}).get("task_definition") is True,
                f"Expected references to the new revision for {service}")
        check_fields(service_change, {"task_definition"}, ecs)
        allowed.update({task, ecs})
    for address, change in managed.items():
        require(change["actions"] == ["no-op"] or address in allowed,
                f"Unexpected planned resource action: {address}")
    return sorted(allowed)


def check_fields(change, allowed, address):
    before, after = change["before"], change["after"]
    unknown = change.get("after_unknown", {})
    for key in set(before) | set(after) | set(unknown):
        require(key in allowed or (before.get(key) == after.get(key) and not unknown.get(key)),
                f"Unapproved field change in {address}: {key}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    try:
        plan = json.load(sys.stdin)
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        changes = validate(plan, manifest)
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(1, f"QA release plan rejected: {error}\n")
    print("\n".join(changes) or "No ECS changes required.")


if __name__ == "__main__":
    main()
