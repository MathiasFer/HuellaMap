"""Verify that all running QA service replicas use the candidate image digests."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

REPORTS_PATHS = json.loads((Path(__file__).resolve().parents[1] /
                            "infrastructure/terraform/modules/reports-ecs/serving-paths.json")
                           .read_text(encoding="utf-8"))


LIVE = {
    "identity-service": ("huellamap-qa-identity-fargate", "huellamap-qa-identity", "identity",
                         {"huellamap-qa-identity-ecs"}),
    "reports-service": ("huellamap-qa-reports", "reports", "reports",
                        {"huellamap-qa-reports", "huellamap-qa-reports-api"}),
}


def require_target_health(actual, expected):
    registered = {(item["Target"]["Id"], item["Target"]["Port"]): item["TargetHealth"]["State"]
                  for item in actual}
    if (any(registered.get(target) != "healthy" for target in expected)
            or {target for target, state in registered.items() if state == "healthy"} != expected):
        raise ValueError("Healthy targets differ from candidate replicas")


def require_serving_rule(group, name):
    data = aws("elbv2", "describe-target-groups", "--target-group-arns", group)["TargetGroups"]
    if len(data) != 1 or data[0]["TargetType"] != "ip" or len(data[0]["LoadBalancerArns"]) != 1:
        raise ValueError("Expected one ALB for the approved IP target group")
    listeners = aws("elbv2", "describe-listeners", "--load-balancer-arn",
                    data[0]["LoadBalancerArns"][0])["Listeners"]
    private = name == "huellamap-qa-reports-api"
    path = "/auth" if name == "huellamap-qa-identity-ecs" else "/api/reports"
    paths = set(REPORTS_PATHS) if path == "/api/reports" else {path, path + "/*"}
    expected = {"path-pattern": paths}
    if not private:
        expected["host-header"] = {"qa.huellamap.dynv6.net"}
    matched = []
    for listener in listeners:
        if not private and listener["Protocol"] != "HTTPS":
            continue
        rules = aws("elbv2", "describe-rules", "--listener-arn", listener["ListenerArn"])["Rules"]
        for rule in rules:
            conditions = {item["Field"]: set(item.get("Values", [])) for item in rule["Conditions"]}
            actions = rule["Actions"]
            if conditions == expected and len(actions) == 1 and actions[0].get("TargetGroupArn") == group:
                matched.append(listener["ListenerArn"])
    if len(matched) != 1:
        raise ValueError("Expected exactly one canonical serving route")
    if private:
        apis = aws("apigatewayv2", "get-apis")["Items"]
        ids = [api["ApiId"] for api in apis if api["Name"] == "huellamap-qa-reports-pilot"]
        if len(ids) != 1:
            raise ValueError("Expected one QA Reports HTTP API")
        integrations = aws("apigatewayv2", "get-integrations", "--api-id", ids[0])["Items"]
        targets = {"integrations/" + entry["IntegrationId"] for entry in integrations
                   if entry["IntegrationUri"] == matched[0] and entry["ConnectionType"] == "VPC_LINK"}
        routes = aws("apigatewayv2", "get-routes", "--api-id", ids[0])["Items"]
        reports = [route for route in routes if route["RouteKey"].split(" ", 1)[-1].startswith("/api/reports")]
        if (not {"GET /api/reports", "GET /api/reports/{reportId}", "POST /api/reports"}
                <= {route["RouteKey"] for route in reports}
                or any(route.get("Target") not in targets for route in reports)):
            raise ValueError("Reports API Gateway routes do not target the canonical listener")
    return matched[0]


def serving_targets(service, tasks, container, groups):
    mappings = service["loadBalancers"]
    if (len(mappings) != len(groups)
            or {item["targetGroupArn"].split("/")[1] for item in mappings} != groups
            or any(item["containerName"] != container or item["containerPort"] != 8080 for item in mappings)):
        raise ValueError("Unexpected serving target groups")
    addresses = {(interface["privateIpv4Address"], 8080) for task in tasks
                 for item in task["containers"] if item["name"] == container
                 for interface in item["networkInterfaces"]}
    if len(addresses) != len(tasks):
        raise ValueError("Expected distinct private task addresses")
    listeners = {}
    for mapping in mappings:
        group = mapping["targetGroupArn"]
        health = aws("elbv2", "describe-target-health", "--target-group-arn", group)
        require_target_health(health["TargetHealthDescriptions"], addresses)
        listeners[group] = require_serving_rule(group, group.split("/")[1])
    return listeners


def aws(*args):
    result = subprocess.run(["aws", *args, "--region", "us-east-1", "--output", "json"],
                            check=True, capture_output=True, text=True)
    return json.loads(result.stdout)


def require_replicas(service, tasks, container_name, digest):
    if service["desiredCount"] < 1 or service["runningCount"] != service["desiredCount"]:
        raise ValueError("Service does not have its desired running capacity")
    if service["pendingCount"] != 0 or len(service["deployments"]) != 1:
        raise ValueError("Service deployment has not stabilized")
    if len(tasks) != service["desiredCount"]:
        raise ValueError("Running task inventory is incomplete")
    for task in tasks:
        if task["lastStatus"] != "RUNNING" or task["taskDefinitionArn"] != service["taskDefinition"]:
            raise ValueError("Running task does not use the active task definition")
        containers = [container for container in task["containers"] if container["name"] == container_name]
        if len(containers) != 1 or containers[0].get("imageDigest") != digest:
            raise ValueError("Running image digest differs from the candidate")


def main():
    try:
        with open(sys.argv[1], encoding="utf-8") as source:
            manifest = json.load(source)
        bindings = json.loads(sys.argv[2])
        if manifest["environment"] != "qa" or aws("sts", "get-caller-identity")["Account"] != "485209667102":
            raise ValueError("Runtime verification is restricted to the QA account")
        if {entry["name"] for entry in manifest["services"]} != set(bindings):
            raise ValueError("Every candidate service needs an approved ECS runtime binding")
        if set(bindings) != set(LIVE) or len(manifest["services"]) != len(LIVE):
            raise ValueError("No approved runtime verifier for this candidate topology")
        revisions = {}
        for entry in manifest["services"]:
            binding = bindings[entry["name"]]
            cluster, name, container, groups = LIVE[entry["name"]]
            if (binding["cluster"], binding["service"], binding["container"]) != (cluster, name, container):
                raise ValueError("Binding does not identify the approved live service")
            marker = aws("ssm", "get-parameter", "--name",
                         f"/huellamap/qa/compute/activation/{entry['name']}")["Parameter"]
            if marker["Type"] != "String" or marker["Value"] != "ecs":
                raise ValueError("No approved verification path for non-ECS compute")
            services = aws("ecs", "describe-services", "--cluster", cluster, "--services", name)
            if services["failures"] or len(services["services"]) != 1:
                raise ValueError("ECS service is missing")
            service = services["services"][0]
            task_ids = aws("ecs", "list-tasks", "--cluster", cluster, "--service-name", name,
                           "--desired-status", "RUNNING")["taskArns"]
            tasks = []
            for index in range(0, len(task_ids), 100):
                description = aws("ecs", "describe-tasks", "--cluster", cluster, "--tasks", *task_ids[index:index + 100])
                if description["failures"]:
                    raise ValueError("Could not verify every ECS task")
                tasks.extend(description["tasks"])
            require_replicas(service, tasks, binding["container"], entry["digest"])
            revisions[entry["name"]] = {"binding": binding, "revision": service["taskDefinition"],
                                         "digest": entry["digest"],
                                         "target_groups": serving_targets(service, tasks, container, groups)}
            print(f"{entry['name']}: verified all ECS replicas")
        if len(sys.argv) > 3:
            identity = json.dumps(revisions, sort_keys=True, separators=(",", ":")).encode()
            Path(sys.argv[3]).write_text(hashlib.sha256(identity).hexdigest() + "\n", encoding="ascii")
    except (KeyError, ValueError, TypeError, IndexError, OSError, subprocess.CalledProcessError) as error:
        print(f"QA runtime verification failed: {type(error).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
