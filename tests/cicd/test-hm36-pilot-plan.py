#!/usr/bin/env python3
"""Assert the isolated ECS pilots remain parked and separate in the canonical QA plan."""

import json
import re
import sys


def check(condition, message):
    if not condition:
        raise SystemExit(message)


plan = json.load(sys.stdin)
resources = {item["address"]: item["values"] for item in plan["planned_values"]["root_module"]["resources"]}
role = "arn:aws:iam::485209667102:role/LabRole"
allowed_refs = {
    "identity_pilot": {"DB_PASSWORD", "ADMIN_PASSWORD", "TLS_CERTIFICATE", "TLS_KEY", "TLS_CA"},
    "reports_real_pilot": {"DB_PASSWORD", "STORAGE_PASSWORD", "STORAGE_ENCRYPTION_KEY"},
}
allowed_sources = {
    "identity_pilot": "identity-ecs-pilot",
    "reports_real_pilot": "reports-real-pilot",
}
rds_refs = {
    "identity_pilot": "/huellamap/qa/rds/pilot/keycloak/DB_PASSWORD",
    "reports_real_pilot": "/huellamap/qa/rds/pilot/reports/DB_PASSWORD",
}
for pilot in allowed_refs:
    service = resources[f"aws_ecs_service.{pilot}[0]"]
    task = resources[f"aws_ecs_task_definition.{pilot}[0]"]
    check(service["desired_count"] == 0, f"{pilot} must be parked in canonical QA")
    check(not service.get("load_balancer"), f"{pilot} must not alter ALB routing")
    check(service["platform_version"] == "1.4.0", f"{pilot} needs verified SSM environment injection")
    check(
        task["execution_role_arn"] == role and not task.get("task_role_arn"),
        f"{pilot} must keep LabRole execution-only",
    )
    for container in json.loads(task["container_definitions"]):
        check(re.search(r"@sha256:[0-9a-f]{64}$", container["image"]), "Mutable image in a pilot task")
        prefix = f"arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/{allowed_sources[pilot]}/"
        for secret in container.get("secrets", []):
            reference = secret["valueFrom"]
            check(
                (reference.startswith(prefix) and reference.removeprefix(prefix) in allowed_refs[pilot])
                or reference == "arn:aws:ssm:us-east-1:485209667102:parameter" + rds_refs[pilot],
                f"Unexpected SSM reference in parked {pilot}",
            )
        environment = {item["name"]: item["value"] for item in container.get("environment", [])}
        check(environment.get("PILOT_IDENTITY_IP") in (None, "unused"), "Stale Identity task IP in the parked plan")
        if container["name"] == "reports":
            storage = "http://127.0.0.1:5000"
            check(environment.get("S3_ENDPOINT") == storage, "Reports client must use isolated SeaweedFS")
            check(environment.get("S3_SIGNING_ENDPOINT") == storage, "Reports signer must use isolated SeaweedFS")

ingress = resources.get("aws_vpc_security_group_ingress_rule.identity_pilot_from_reports[0]")
if ingress:
    check(ingress["from_port"] == ingress["to_port"] == 8443, "Unexpected pilot ingress port")
    check(not ingress.get("cidr_ipv4") and not ingress.get("cidr_ipv6"), "Pilot ingress must be SG-scoped")

rds_changes = [item for item in plan["resource_changes"] if item["address"].startswith("module.postgres_rds[0].")]
if rds_changes:
    instance = next(item["change"]["after"] for item in rds_changes if item["type"] == "aws_db_instance")
    check(
        not instance["publicly_accessible"]
        and instance["storage_encrypted"]
        and instance["deletion_protection"]
        and instance["manage_master_user_password"]
        and instance["backup_retention_period"] >= 1
        and not instance["skip_final_snapshot"],
        "The canonical RDS instance must preserve the security baseline",
    )
    check(
        all(not item["change"].get("after") for item in rds_changes if "rehearsal_data_host" in item["address"]),
        "The rehearsal network exception must not persist",
    )

legacy = next(
    resource for resource in plan["resource_changes"]
    if resource["address"] == "module.reports_ecs[0].aws_ecs_service.this"
)
check(legacy["change"]["after"]["desired_count"] == 0, "Synthetic Reports ECS service must stay parked")
print("PASS: two isolated real QA pilots and the existing synthetic service are parked")
