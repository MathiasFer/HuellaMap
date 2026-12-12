"""Verify that all running QA service replicas use the candidate image digests."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys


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
        revisions = {}
        for entry in manifest["services"]:
            binding = bindings[entry["name"]]
            cluster, name = binding["cluster"], binding["service"]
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
                                         "digest": entry["digest"]}
            print(f"{entry['name']}: verified all ECS replicas")
        if len(sys.argv) > 3:
            identity = json.dumps(revisions, sort_keys=True, separators=(",", ":")).encode()
            Path(sys.argv[3]).write_text(hashlib.sha256(identity).hexdigest() + "\n", encoding="ascii")
    except (KeyError, ValueError, TypeError, OSError, subprocess.CalledProcessError) as error:
        print(f"QA runtime verification failed: {type(error).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
