"""Allow only exact QA image rollouts through the canonical Terraform stack."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

import deployment_target

REPORTS_PATHS = json.loads((Path(__file__).resolve().parents[1] /
                            "infrastructure/terraform/modules/reports-ecs/serving-paths.json")
                           .read_text(encoding="utf-8"))

ENVIRONMENT = os.environ.get("RELEASE_ENVIRONMENT", "qa")
TARGET = deployment_target.load(ENVIRONMENT)
ACCOUNT = TARGET["account_id"]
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
# HM-38: runtime settings a tested image requires and the live revision lacks. Only this exact name and
# value may be added to the application container; nothing may be changed or removed.
APPROVED_ENVIRONMENT = {
    "reports-service": {
        "REPORTS_STORAGE_BROKER_SIGNING_HOST": "huellamap-reports-qa-485209667102.s3.us-east-1.amazonaws.com",
    },
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def images(manifest):
    require(manifest.get("environment") == ENVIRONMENT, "Unexpected release environment")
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


def ecs_defaults(entry):
    """Drop values ECS fills in for an awsvpc container (cpu 0, hostPort = containerPort): the live
    revision carries them and the rendered configuration does not."""
    entry = {key: value for key, value in entry.items() if not (key == "cpu" and value == 0)}
    if isinstance(entry.get("portMappings"), list):
        entry["portMappings"] = [
            {key: value for key, value in mapping.items()
             if not (key == "hostPort" and value == mapping.get("containerPort"))}
            for mapping in entry["portMappings"]]
    return entry


def approved_environment(service, old, new):
    """Adds to the previous container the approved settings the new one carries with their exact value."""
    current = {item["name"] for item in old.get("environment") or []}
    rendered = {item["name"]: item.get("value") for item in new.get("environment") or []}
    additions = [{"name": name, "value": value} for name, value in APPROVED_ENVIRONMENT.get(service, {}).items()
                 if TARGET["stack"] == "platform" and name not in current and rendered.get(name) == value]
    if additions:
        old["environment"] = sorted((old.get("environment") or []) + additions, key=lambda item: item["name"])


def container_settings(entries):
    provider_empty_lists = {"environment", "mountPoints", "portMappings", "systemControls", "volumesFrom"}
    return [{key: value for key, value in ecs_defaults(entry).items()
             if key not in provider_empty_lists or value != []} for entry in entries]


def validate_bootstrap(plan, manifest):
    """A fresh ECS/RDS environment may create resources, but it never destroys state or rolls images back."""
    require(TARGET["stack"] != "clean-platform", "Use the reviewed clean account bootstrap for initial creations")
    require(plan.get("complete") is True and not plan.get("errored"), "Incomplete Terraform plan")
    expected = images(manifest)
    rows = [row for row in plan["resource_changes"] if row["mode"] == "managed" and not row.get("deposed")]
    managed = {row["address"]: row["change"] for row in rows}
    _, service, _ = BINDINGS["reports-service"]
    for address, change in managed.items():
        actions = change["actions"]
        allowed = (["create"], ["no-op"], ["update"]) if address == service else (["create"], ["no-op"])
        require(actions in allowed,
                f"Bootstrap plan may not replace, delete or update {address}: {actions}")
    for name, (task, _, container) in BINDINGS.items():
        require(task in managed, f"Bootstrap plan is missing the {name} task definition")
        containers = json.loads(managed[task]["after"]["container_definitions"])
        application = [entry for entry in containers if entry["name"] == container]
        require(len(application) == 1 and application[0]["image"] == expected[name],
                f"Bootstrap {name} task definition does not match the manifest")
    if service in managed and managed[service]["actions"] == ["create"]:
        require(managed[service]["after"].get("desired_count") == 0,
                "Bootstrap must create Reports with desired_count=0")
    return sorted(address for address, change in managed.items()
                  if change["actions"] != ["no-op"])


def validate(plan, manifest):
    require(plan.get("complete") is True and not plan.get("errored"), "Incomplete Terraform plan")
    expected = images(manifest)
    rows = [row for row in plan["resource_changes"] if row["mode"] == "managed"]
    managed = {row["address"]: row["change"] for row in rows if not row.get("deposed")}
    deposed = [row for row in rows if row.get("deposed")]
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
        approved_environment(service, old, application[0])
        require(container_settings(before) == container_settings(containers), f"Unexpected container configuration change for {service}")
        require(change["actions"] == ["create", "delete"], f"Expected a new task revision for {service}")
        check_fields(change, TASK_METADATA | {"container_definitions"}, task)
        service_change = managed[ecs]
        require(service_change["actions"] == ["update"], f"Expected ECS service update for {service}")
        require(service_change.get("after_unknown", {}).get("task_definition") is True,
                f"Expected references to the new revision for {service}")
        check_fields(service_change, {"task_definition"}, ecs)
        allowed.update({task, ecs})
    if TARGET["stack"] == "clean-platform":
        require(manifest.get("deployment_target") == TARGET, "Wrong clean deployment target")
        approved = projection_images(manifest)
        web = manifest["web"]
        require(web["name"] == "web" and web["repository"] == "huellamap/web" and
                re.fullmatch(r"sha256:[0-9a-f]{64}", web["digest"]), "Invalid approved web image")
        approved["web"] = f"{REGISTRY}/huellamap/web@{web['digest']}"
        allowed.update(projection_rollouts(managed, approved))
        allowed.update(realm_image_rollout(managed, expected["identity-service"]))
    else:
        allowed.update(kafka_tls_changes(managed, projection_images(manifest)))
        allowed.update(geocoding_route_changes(managed))
    for address, change in managed.items():
        require(change["actions"] == ["no-op"] or address in allowed,
                f"Unexpected planned resource action: {address}")
    check_deposed(deposed, managed, allowed)
    return sorted(allowed)


def validate_identity_cleanup(plan, manifest):
    """Deregister only the obsolete revision left by the interrupted clean QA rollout."""
    require(ENVIRONMENT == "qa" and TARGET["stack"] == "clean-platform"
            and manifest.get("deployment_target") == TARGET, "Identity cleanup requires clean QA")
    require(plan.get("applyable") is True and not plan.get("errored"), "Unusable Identity cleanup plan")
    address, _, _ = BINDINGS["identity-service"]
    rows = [row for row in plan["resource_changes"] if row["mode"] == "managed"]
    changed = [row for row in rows if row["change"]["actions"] != ["no-op"]]
    require(len(changed) == 1 and changed[0]["address"] == address and changed[0].get("deposed"),
            "Identity cleanup may change only the deposed Identity task revision")
    old = changed[0]["change"]
    family = "huellamap-qa-identity"
    arn = f"arn:aws:ecs:us-east-1:{ACCOUNT}:task-definition/{family}:1"
    require(old["actions"] == ["delete"] and old["after"] is None
            and (old["before"]["family"], old["before"]["revision"], old["before"]["arn"]) == (family, 1, arn),
            "Identity cleanup only deregisters the obsolete revision 1")
    current = [row["change"]["after"] for row in rows if row["address"] == address and not row.get("deposed")]
    require(len(current) == 1 and current[0]["family"] == family and current[0]["revision"] > 1,
            "Missing newer unchanged Identity task revision")
    definitions = json.loads(current[0]["container_definitions"])
    require([item["image"] for item in definitions if item["name"] == "identity"]
            == [images(manifest)["identity-service"]], "Current Identity revision does not match the approved image")
    return [f"{address} (deposed revision 1)"]


def validate_realm_recovery(plan, manifest):
    """Only register the missing clean QA realm task definition."""
    require(ENVIRONMENT == "qa" and TARGET["stack"] == "clean-platform"
            and manifest.get("deployment_target") == TARGET, "Realm recovery requires clean QA")
    require(plan.get("applyable") is True and not plan.get("errored"), "Unusable realm recovery plan")
    address = 'aws_ecs_task_definition.realm["live"]'
    changes = [row for row in plan["resource_changes"]
               if row["mode"] == "managed" and row["change"]["actions"] != ["no-op"]]
    require(len(changes) == 1 and changes[0]["address"] == address and not changes[0].get("deposed"),
            "Realm recovery may change only the missing realm task")
    change = changes[0]["change"]
    require(change["actions"] == ["create"] and change["before"] is None, "Realm recovery only registers a missing task")
    after = change["after"]
    require(after["family"] == "huellamap-qa-identity-realm", "Unexpected realm task family")
    containers = json.loads(after["container_definitions"])
    require(sorted(row["name"] for row in containers) == ["administrator", "rds-ca", "reconcile"],
            "Unexpected realm task containers")
    require([row["image"] for row in containers if row["name"] == "administrator"]
            == [images(manifest)["identity-service"]], "Realm task image differs from the approved Identity digest")
    return [address]


def realm_image_rollout(managed, approved_image):
    """The one-off realm definition follows Identity's image without executing the task."""
    address = 'aws_ecs_task_definition.realm["live"]'
    change = managed.get(address)
    if change is None or change["actions"] == ["no-op"]:
        return set()
    require(sorted(change["actions"]) == ["create", "delete"], "Expected a replacement realm task revision")
    check_fields(change, TASK_METADATA | {"container_definitions"}, address)
    before = json.loads(change["before"]["container_definitions"])
    after = json.loads(change["after"]["container_definitions"])
    admins = [item for item in before if item["name"] == "administrator"]
    require(len(admins) == 1 and re.fullmatch(
        rf"{re.escape(REGISTRY)}/huellamap/identity-service@sha256:[a-f0-9]{{64}}", admins[0]["image"]
    ) and admins[0]["image"] != approved_image, "Expected a previous immutable realm image")
    admins[0]["image"] = approved_image
    require(container_settings(before) == container_settings(after), "Unexpected realm task configuration change")
    return {address}


NEW_SERVICES = ("organization", "scraper", "enrichment", "deduplication")
SCRAPER_SCHEDULE = "aws_scheduler_schedule.scraper[0]"


def scraper_schedule(managed):
    """The schedule may only follow the new revision of the task that it starts."""
    change = managed.get(SCRAPER_SCHEDULE)
    if change is None or change["actions"] == ["no-op"]:
        return set()
    require(change["actions"] == ["update"], "Unexpected action on the scraper schedule")
    check_fields(change, {"target"}, SCRAPER_SCHEDULE)

    def target(value):
        value = json.loads(json.dumps(value))
        for parameters in value[0]["ecs_parameters"]:
            parameters.pop("task_definition_arn", None)
        return value

    unknown = (change.get("after_unknown") or {}).get("target") or []
    require(target(change["before"]["target"]) == target(change["after"]["target"])
            and not (unknown and marked(target(unknown))), "The scraper schedule may change only its task revision")
    return {SCRAPER_SCHEDULE}


def projection_rollouts(managed, approved):
    """Clean stack: a projection changes only to the image tested for this release."""
    allowed = set()
    for service in approved:
        module = f'module.projection_ecs["{service}"].'
        task, ecs = module + "aws_ecs_task_definition.this", module + "aws_ecs_service.this"
        if service == "web":
            task, ecs = 'aws_ecs_task_definition.web["live"]', 'aws_ecs_service.web["live"]'
        elif service in NEW_SERVICES:
            task, ecs = f"module.{service}[0].aws_ecs_task_definition.this", f'module.{service}[0].aws_ecs_service.this["live"]'
        started = service == "scraper"  # A task that its schedule starts: it has no ECS service.
        require(task in managed and (started or ecs in managed), f"Missing clean resources for {service}")
        # A new service has several containers of its image, and the one that renews its storage credentials.
        own = (lambda item: item["name"] != "storage-credentials") if service in NEW_SERVICES else (lambda item: item["name"] == service)
        new = [item["image"] for item in json.loads(managed[task]["after"]["container_definitions"]) if own(item)]
        require(set(new) == {approved[service]} and (service in NEW_SERVICES or len(new) == 1),
                f"Terraform image differs from the approved {service} image")
        if managed[task]["actions"] == ["no-op"]:
            continue
        change = managed[task]
        require(change["actions"] == ["create", "delete"] and (started or managed[ecs]["actions"] == ["update"]),
                f"Expected only a new task revision for {service}")
        check_fields(change, TASK_METADATA | {"container_definitions"}, task)
        before = json.loads(change["before"]["container_definitions"])
        after = json.loads(change["after"]["container_definitions"])
        application = [entry for entry in before if own(entry)]
        require(len(application) == len(new), f"{service} is not in this release")
        for entry in application:
            entry["image"] = approved[service]
        require(container_settings(before) == container_settings(after),
                f"Unexpected container configuration change for {service}")
        allowed.add(task)
        if started:
            allowed.update(scraper_schedule(managed))
        else:
            check_fields(managed[ecs], {"task_definition"}, ecs)
            allowed.add(ecs)
    return allowed


GEOCODING_PATH, = set(REPORTS_PATHS) - {"/api/reports", "/api/reports/*"}
REPORTS_ROUTE_RULES = tuple(f'module.reports_ecs_intermediary[0].aws_lb_listener_rule.{rule}["live"]'
                            for rule in ("intermediary_public", "intermediary_api"))


def without_geocoding(conditions):
    """Listener rule conditions in a canonical order, with the approved geocoding path removed."""
    result = []
    for block in conditions or []:
        block = json.loads(json.dumps(block))
        for pattern in block.get("path_pattern") or []:
            pattern["values"] = sorted(value for value in pattern.get("values") or [] if value != GEOCODING_PATH)
        result.append(json.dumps(block, sort_keys=True))
    return sorted(result)


def geocoding_route_changes(managed):
    """HM-38: Reports on ECS also serves /api/geocoding/*. The only approved listener rule change is
    adding that path to the two existing Reports rules; host, other paths, priority and action stay."""
    allowed = set()
    for address in REPORTS_ROUTE_RULES:
        if address not in managed or managed[address]["actions"] == ["no-op"]:
            continue
        change = managed[address]
        require(change["actions"] == ["update"], f"Unexpected action on {address}")
        check_fields(change, {"condition"}, address)
        require(not marked((change.get("after_unknown") or {}).get("condition")), f"Unknown route condition in {address}")
        before, after = change["before"].get("condition"), change["after"].get("condition")
        paths = [value for block in after or [] for pattern in block.get("path_pattern") or []
                 for value in pattern.get("values") or []]
        require(paths.count(GEOCODING_PATH) == 1 and "/api/reports" in paths,
                f"Only the geocoding path may be added to {address}")
        require(without_geocoding(before) == without_geocoding(after), f"Unexpected route change in {address}")
        allowed.add(address)
    return allowed


def check_deposed(deposed, managed, allowed):
    """A create_before_destroy apply that stops early leaves the previous task definition revision deposed.
    The only approved deposed action is deregistering such a revision of a task definition this release
    replaces, from the same family; Terraform does it after the services move to the new revision."""
    for row in deposed:
        address, change = row["address"], row["change"]
        current = managed.get(address)
        require(".aws_ecs_task_definition." in f".{address}" and address in allowed and current is not None,
                f"Unexpected deposed object: {address}")
        require(change["actions"] == ["delete"] and change.get("after") is None,
                f"Unexpected action on deposed object: {address}")
        old = change.get("before") or {}
        require(old.get("family") and old.get("family") == (current.get("before") or {}).get("family")
                and old.get("revision") != (current.get("before") or {}).get("revision"),
                f"Deposed object is not a previous revision of {address}")


KAFKA_TLS_PORT = 9094
KAFKA_TLS_ENVIRONMENT = {"KAFKA_BOOTSTRAP_SERVERS": f"10.10.10.10:{KAFKA_TLS_PORT}",
                         "SPRING_KAFKA_SECURITY_PROTOCOL": "SSL",
                         "SPRING_KAFKA_SSL_TRUST_STORE_TYPE": "PEM", "SPRING_KAFKA_SSL_KEY_STORE_TYPE": "PEM"}
RULE_FIELDS = {"arn", "id", "security_group_rule_id", "tags_all", "from_port", "to_port"}


def kafka_tls_secrets(service):
    prefix = f"arn:aws:ssm:us-east-1:{ACCOUNT}:parameter/huellamap/qa/kafka"
    return {"SPRING_KAFKA_SSL_TRUST_STORE_CERTIFICATES": f"{prefix}/ca-pem",
            "SPRING_KAFKA_SSL_KEY_STORE_CERTIFICATE_CHAIN": f"{prefix}/{service}/certificate-pem",
            "SPRING_KAFKA_SSL_KEY_STORE_KEY": f"{prefix}/{service}/key-pem"}


def projection_images(manifest):
    """Projection images Deploy QA pushed after checking them against the tested candidate."""
    result = {}
    for entry in manifest.get("projections", []):
        service = entry["name"]
        known = ("search-service", "analytics-service", *(("map-service", *(f"{name}-service" for name in NEW_SERVICES))
                                                          if TARGET["stack"] == "clean-platform" and ENVIRONMENT == "qa" else ()))
        require(service in known and entry["repository"] == f"huellamap/{service}",
                "Unexpected projection image")
        require(re.fullmatch(r"sha256:[0-9a-f]{64}", entry["digest"]), "Invalid ECR image digest")
        result[service.removesuffix("-service")] = f"{REGISTRY}/{entry['repository']}@{entry['digest']}"
    return result


def kafka_tls_changes(managed, images=None):
    """HM-38: approved projection changes are the move of a paused consumer to Kafka mutual TLS and
    a new image only when it is the candidate-verified digest of this release."""
    images = images or {}
    allowed = set()
    for service in ("search", "analytics"):
        module = f'module.projection_ecs["{service}"].'
        task, ecs = module + "aws_ecs_task_definition.this", module + "aws_ecs_service.this"
        if task not in managed or managed[task]["actions"] == ["no-op"]:
            continue
        change = managed[task]
        require(change["actions"] == ["create", "delete"], f"Expected a new task revision for {service}")
        check_fields(change, TASK_METADATA | {"container_definitions"}, task)
        before = json.loads(change["before"]["container_definitions"])
        after = json.loads(change["after"]["container_definitions"])
        require(len(before) == len(after) == 1, f"Unexpected containers for {service}")
        old, new = before[0], after[0]
        old_env = {item["name"]: item["value"] for item in old.pop("environment", [])}
        new_env = {item["name"]: item["value"] for item in new.pop("environment", [])}
        old_secrets = {item["name"]: item["valueFrom"] for item in old.pop("secrets", [])}
        new_secrets = {item["name"]: item["valueFrom"] for item in new.pop("secrets", [])}
        if new.get("image") != old.get("image"):
            require(new.get("image") == images.get(service), f"{service} image is not this release's tested candidate")
            old["image"] = new["image"]
        require(container_settings([old]) == container_settings([new]),
                f"Unexpected container configuration change for {service}")
        require(new_env.get(f"{service.upper()}_CONSUMER_ENABLED") == "false", f"{service} consumer must stay paused")
        require(new_env == {**old_env, **KAFKA_TLS_ENVIRONMENT}, f"Unexpected environment change for {service}")
        require(new_secrets == {**old_secrets, **kafka_tls_secrets(service)}, f"Unexpected secret change for {service}")
        service_change = managed[ecs]
        require(service_change["actions"] == ["update"], f"Expected ECS service update for {service}")
        check_fields(service_change, {"task_definition"}, ecs)
        allowed.update({task, ecs})
        for rule in ('aws_vpc_security_group_egress_rule.task_to_data["kafka"]',
                     'aws_vpc_security_group_ingress_rule.data_from_task["kafka"]'):
            address = module + rule
            if address not in managed or managed[address]["actions"] == ["no-op"]:
                continue
            rule_change = managed[address]
            require(sorted(rule_change["actions"]) in (["update"], ["create", "delete"]), f"Unexpected action on {address}")
            require(rule_change["after"].get("from_port") == rule_change["after"].get("to_port") == KAFKA_TLS_PORT,
                    f"Kafka rule must open only the TLS port: {address}")
            check_fields(rule_change, RULE_FIELDS, address)
            allowed.add(address)
    return allowed


def unset(value):
    """An optional field the state stores empty ("", false, [], {}) and the configuration as null."""
    return value is None or value is False or value in ("", [], {})


def marked(unknown):
    """True when Terraform's after_unknown marks any part of a value as unknown. Nested blocks carry
    their structure with false leaves ([false], [{}]): those mark nothing."""
    if isinstance(unknown, dict):
        return any(marked(value) for value in unknown.values())
    if isinstance(unknown, list):
        return any(marked(value) for value in unknown)
    return unknown is True


# Optional+Computed task definition arguments this stack never sets: a replacement leaves them
# unknown until ECS registers the revision with its default. Accepted only from that default.
COMPUTED_DEFAULTS = {"enable_fault_injection": False}


def volumes_equivalent(before, after, unknown):
    """Task volumes by name. configure_at_launch is Optional+Computed and only its false default may
    turn unknown; every other volume setting must stay identical and known."""
    before, after, unknown = before or [], after or [], unknown or []
    if not isinstance(unknown, list):
        return False
    by_name = {volume.get("name"): volume for volume in before}
    if len(before) != len(after) or len(by_name) != len(before) or len(unknown) not in (0, len(after)):
        return False
    for index, new in enumerate(after):
        old = dict(by_name.get(new.get("name"), {}))
        marks = dict(unknown[index]) if unknown else {}
        if ("configure_at_launch" not in new and marks.get("configure_at_launch") is True
                and old.get("configure_at_launch") is False):
            old.pop("configure_at_launch")
            marks.pop("configure_at_launch")
        if not old or marked(marks) or old != new:
            return False
    return True


def field_changed(key, before, after, unknown):
    if key == "volume":
        return not volumes_equivalent(before.get(key), after.get(key), unknown.get(key))
    if key in COMPUTED_DEFAULTS and unknown.get(key) is True:
        return not (before.get(key) == COMPUTED_DEFAULTS[key] and after.get(key) is None)
    if marked(unknown.get(key)):
        return True
    old, new = before.get(key), after.get(key)
    return not (old == new or (unset(old) and unset(new)))


def check_fields(change, allowed, address):
    before, after = change["before"], change["after"]
    unknown = change.get("after_unknown", {})
    changed = sorted(key for key in set(before) | set(after) | set(unknown)
                     if key not in allowed and field_changed(key, before, after, unknown))
    require(not changed, f"Unapproved field change in {address}: {', '.join(changed)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--bootstrap", action="store_true")
    modes.add_argument("--realm-recovery", action="store_true")
    modes.add_argument("--identity-cleanup", action="store_true")
    args = parser.parse_args()
    try:
        plan = json.load(sys.stdin)
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        validator = validate
        if args.bootstrap:
            validator = validate_bootstrap
        elif args.realm_recovery:
            validator = validate_realm_recovery
        elif args.identity_cleanup:
            validator = validate_identity_cleanup
        changes = validator(plan, manifest)
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(1, f"QA release plan rejected: {error}\n")
    print("\n".join(changes) or "No ECS changes required.")


if __name__ == "__main__":
    main()
