"""Rules of the disposable QA environment, used by scripts/clean_account.py.

They decide what a teardown may delete, which resources move to the persistent state, and which workflows block it.
A resource type that nobody classified is refused, so a new one cannot be destroyed by accident.
"""
import json
from pathlib import Path
import re

# Rebuilt by "up" from Terraform, the sealed release and the verified backup.
DISPOSABLE = {
    "aws_apigatewayv2_api", "aws_apigatewayv2_authorizer", "aws_apigatewayv2_integration", "aws_apigatewayv2_route",
    "aws_apigatewayv2_stage", "aws_apigatewayv2_vpc_link", "aws_appautoscaling_policy", "aws_appautoscaling_target",
    "aws_cloudwatch_log_group", "aws_db_instance", "aws_db_parameter_group", "aws_db_subnet_group", "aws_ecs_cluster",
    "aws_ecs_service", "aws_ecs_task_definition", "aws_instance", "aws_lambda_function", "aws_lambda_permission", "aws_lb", "aws_lb_listener", "aws_lb_listener_rule",
    "aws_lb_target_group", "aws_lb_target_group_attachment", "aws_s3_bucket_notification",
    "aws_security_group", "aws_security_group_rule", "aws_sqs_queue",
    # Only files that Terraform wrote, such as the ones of the data host. It never manages a photo.
    "aws_s3_object",
    "aws_volume_attachment", "aws_vpc_security_group_egress_rule", "aws_vpc_security_group_ingress_rule", "terraform_data",
}
# Losing one of these means losing data, the approved images, the certificate or the network.
PERSISTENT = {
    "aws_acm_certificate", "aws_ebs_volume", "aws_ecr_lifecycle_policy", "aws_ecr_registry_scanning_configuration",
    "aws_ecr_repository", "aws_internet_gateway", "aws_route", "aws_route_table", "aws_route_table_association",
    "aws_s3_bucket_lifecycle_configuration", "aws_s3_bucket_ownership_controls", "aws_s3_bucket_policy",
    "aws_s3_bucket_public_access_block", "aws_s3_bucket_server_side_encryption_configuration", "aws_subnet", "aws_vpc",
    "aws_vpc_endpoint", "aws_ssm_document",
}
# (address in clean-platform, address in clean-persistent)
MOVES = (
    ("module.networking", "module.networking"),
    ("module.ecr", "module.ecr"),
    ("aws_acm_certificate.public", "aws_acm_certificate.public"),
    ("aws_s3_bucket_public_access_block.report_photos", "aws_s3_bucket_public_access_block.report_photos"),
    ("aws_s3_bucket_ownership_controls.report_photos", "aws_s3_bucket_ownership_controls.report_photos"),
    ("aws_s3_bucket_server_side_encryption_configuration.report_photos",
     "aws_s3_bucket_server_side_encryption_configuration.report_photos"),
    ("aws_s3_bucket_policy.report_photos", "aws_s3_bucket_policy.report_photos"),
    ("module.data_host[0].aws_ebs_volume.this", "aws_ebs_volume.data"),
)
# Workflows that read or change a deployed environment. Pull request checks never touch AWS.
DEPLOYMENTS = {"deploy-qa.yml", "deploy-prod.yml", "qa-ecs-terraform-release.yml", "rollback.yml", "terraform.yml",
               "validate-qa-reports-v3.yml"}
# The versions of these from before the separation could plan a second network, or seal and activate a release. They stay disabled from
# before the separation until the branch qa has the new code. "terraform.yml" is not here: it is also a check of the pull requests,
# and it can only plan.
THAWED = ("deploy-qa.yml", "qa-ecs-terraform-release.yml")
INCOMPATIBLE = (*THAWED, "rollback.yml")
GATES = ("openapi.yml", "branch-policy.yml", "ci.yml", "qa-candidate.yml", "prod-promotion-gates.yml", "prod-foundation.yml", "terraform.yml",
         "native-packages.yml")
ACTIVE_STATUSES = ("in_progress", "queued", "waiting", "pending", "requested")
GATES += ("api-smoke.yml",)


def changes(document):
    return [row for row in document.get("resource_changes", [])
            if row.get("mode", "managed") == "managed" and row["change"]["actions"] not in (["no-op"], ["read"])]


def identifiers(value):
    """Every text inside the persistent outputs."""
    if isinstance(value, dict):
        return set().union(*map(identifiers, value.values()), set())
    if isinstance(value, (list, tuple, set)):
        return set().union(*map(identifiers, value), set())
    return {value} if isinstance(value, str) else set()


def check_destroy(document, account, environment, persistent):
    """Addresses that a destroy plan deletes. It stops if the plan does anything else."""
    if document.get("errored") or document.get("complete") is False:
        raise SystemExit("The destroy plan is not complete, so nothing was destroyed")
    kept, refused, accepted = identifiers(persistent), [], []
    for row in changes(document):
        before = row["change"].get("before") or {}
        reasons = []
        if row["change"]["actions"] != ["delete"]:
            reasons.append("it is not a deletion")
        qa_access_disposable = environment == "qa" and (
            (row["type"] == "aws_vpc_endpoint" and row["address"] in {
                'aws_vpc_endpoint.database_bastion_ssm["ssm"]',
                'aws_vpc_endpoint.database_bastion_ssm["ssmmessages"]',
            } and before.get("vpc_endpoint_type") == "Interface")
            or (row["type"] == "aws_ssm_document" and row["address"] in {
                "aws_ssm_document.database_bastion[0]", "aws_ssm_document.grafana_tunnel[0]",
            }
                and before.get("document_type") == "Session")
        )
        if row["type"] in PERSISTENT and not qa_access_disposable:
            reasons.append("it is persistent")
        elif row["type"] not in DISPOSABLE and not qa_access_disposable:
            reasons.append("its type is not classified")
        if {before.get("id"), before.get("arn")} & kept:
            reasons.append("the persistent state owns it")
        if set(re.findall(r"^arn:[^:]+:[^:]+:[^:]*:([0-9]{12}):", str(before.get("arn") or ""))) - {account}:
            reasons.append("it belongs to another account")
        if (before.get("tags_all") or {}).get("Environment", environment) != environment:
            reasons.append("it belongs to another environment")
        accepted.append(row["address"])
        if reasons:
            refused.append(f"{row['address']} ({', '.join(reasons)})")
    if refused:
        raise SystemExit("The destroy plan contains resources that must not be destroyed, so nothing was destroyed:\n  - "
                         + "\n  - ".join(refused))
    return accepted


def differing(row):
    """Attributes that a planned change gives another value."""
    before, after = row["change"].get("before") or {}, row["change"].get("after") or {}
    return {name for name in after if before.get(name) != after[name]}


def check_database_release(document, address):
    """Attributes that change to switch off the deletion protection of RDS. Terraform must change only that."""
    found = set()
    for row in changes(document):
        found |= differing(row)
        if row["address"] != address or row["change"]["actions"] != ["update"] or not unprotects(row):
            raise SystemExit(f"Unexpected change before the teardown: {row['address']} ({', '.join(sorted(differing(row)))})")
    return found


def unprotects(row):
    return differing(row) <= {"deletion_protection", "skip_final_snapshot", "final_snapshot_identifier"}


def ports(container):
    """Port mappings as ECS runs them. In an awsvpc task, AWS adds the host port, which can only be the one of the container."""
    return [{**mapping, "hostPort": mapping.get("hostPort") or mapping.get("containerPort"), "protocol": mapping.get("protocol") or "tcp"}
            for mapping in container.get("portMappings") or []]


def reason(row):
    """Why a task definition or RDS changes, without any value except the image digests, which are public names."""
    if row["type"] == "aws_db_instance":
        return f": {', '.join(sorted(differing(row)))}"
    if row["type"] != "aws_ecs_task_definition" or row["change"]["actions"] == ["create"]:
        return ""
    before, after = row["change"].get("before") or {}, row["change"].get("after") or {}
    if "container_definitions" not in after:
        return ": its containers are only known when it is applied"
    old, new = ({item["name"]: item for item in json.loads(side.get("container_definitions") or "[]")} for side in (before, after))
    parts = [f"{name} {'added' if name in new else 'removed'}" for name in sorted(set(old) ^ set(new))]
    for name in sorted(set(old) & set(new)):
        # AWS returns some fields that Terraform does not write, with their empty value.
        fields = {field for field in set(old[name]) | set(new[name]) if (old[name].get(field) or None) != (new[name].get(field) or None)}
        if (before.get("network_mode"), after.get("network_mode")) == ("awsvpc", "awsvpc") and ports(old[name]) == ports(new[name]):
            fields.discard("portMappings")
        elif "portMappings" in fields:
            fields.discard("portMappings")
            parts.append(f"{name} PORTS {json.dumps(ports(old[name]), sort_keys=True)} -> {json.dumps(ports(new[name]), sort_keys=True)}")
        if "image" in fields:
            parts.append(f"{name} image {old[name]['image'][-64:][:12]} -> {new[name]['image'][-64:][:12]}")
        if others := sorted(fields - {"image"}):
            parts.append(f"{name} {', '.join(others)}")
    # What Terraform itself declares as the cause of the replacement.
    if others := sorted({str(path[0]) for path in row["change"].get("replace_paths") or []} - {"container_definitions"}):
        parts.append(", ".join(others))
    return f": {'; '.join(parts) or 'nothing visible'}"


def resources(state):
    """{(type, id): address} of the managed resources of a state file."""
    found = {}
    for row in state.get("resources", []):
        if row["mode"] == "managed":
            for item in row["instances"]:
                address = ".".join(filter(None, (row.get("module"), row["type"], row["name"])))
                index = f"[{json.dumps(item['index_key'])}]" if "index_key" in item else ""
                found[row["type"], item["attributes"].get("id"), address + index] = address + index
    return found


def content(*states):
    """What the states hold, without the addresses, which change when a resource moves."""
    return sorted((kind, str(identifier)) for state in states for kind, identifier, _ in resources(state) if kind != "terraform_data")


def split_state(original, folder, run):
    """Move the persistent resources to a second state file. It only works on local copies."""
    folder = Path(folder)
    platform, persistent = folder / "platform.tfstate", folder / "persistent.tfstate"
    platform.write_bytes(original)
    before = json.loads(original)
    moved = []
    for source, target in MOVES:
        # An index is only present if the new version of the stack was applied before the separation.
        present = [name for name in (source, f"{source}[0]") if name.startswith("module.") and name.count(".") == 1
                   and any(address.startswith(f"{name}.") for address in resources(before).values())]
        if not present and any(re.sub(r"\[0\]$", "", address) == source for address in resources(before).values()):
            present = [source]
        for name in present:
            run("state", "mv", f"-state={platform}", f"-state-out={persistent}", name, target)
            moved.append(name)
    after = json.loads(platform.read_bytes())
    kept = json.loads(persistent.read_bytes()) if persistent.is_file() else {"resources": []}
    if content(after, kept) != content(before):
        raise SystemExit("The separated states do not hold the same resources as the original")
    if left := [address for (kind, *_), address in resources(after).items() if kind in PERSISTENT]:
        raise SystemExit("These persistent resources would stay in the disposable state: " + ", ".join(left))
    if wrong := [address for (kind, *_), address in resources(kept).items() if kind not in PERSISTENT]:
        raise SystemExit("These resources are not persistent: " + ", ".join(wrong))
    return platform.read_bytes(), persistent.read_bytes() if persistent.is_file() else None, moved


def workflow_states(gh, repository):
    output = gh("api", "--paginate", f"repos/{repository}/actions/workflows?per_page=100", "--jq", ".workflows[] | [.path, .state] | @tsv")
    states = {path.rsplit("/", 1)[-1]: state for path, state in (line.split("\t") for line in output.splitlines())}
    if missing := set(INCOMPATIBLE) - set(states):
        raise SystemExit("GitHub does not list these workflows: " + ", ".join(sorted(missing)))
    return states


def qa_knows_the_separation(gh, repository):
    """The workflows run the code of the branch qa, not the one of this computer."""
    def has(path, text):
        return text in gh("api", "-H", "Accept: application/vnd.github.raw+json", f"repos/{repository}/contents/{path}?ref=qa")
    return has("scripts/clean-qa-delivery.py", "clean_account.SEPARATED") and has(".github/workflows/deploy-qa.yml", "clean_account.py ready")


def not_frozen(gh, repository):
    """Workflows that could still start with code from before the separation."""
    states = workflow_states(gh, repository)
    enabled = [name for name in INCOMPATIBLE if states[name] == "active"]
    return [] if not enabled or qa_knows_the_separation(gh, repository) else enabled


def running_deployments(gh, repository):
    """Deployment runs that did not finish, also the ones that wait for an approval."""
    found = []
    for status in ACTIVE_STATUSES:
        output = gh("api", "--paginate", f"repos/{repository}/actions/runs?status={status}&per_page=100", "--jq",
                    ".workflow_runs[] | [.path, .event, .html_url] | @tsv")
        for line in output.splitlines():
            path, event, address = line.split("\t")
            if path.split("@")[0].rsplit("/", 1)[-1] in DEPLOYMENTS and event != "pull_request":
                found.append(address)
    return found
