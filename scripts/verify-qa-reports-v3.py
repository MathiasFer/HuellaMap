"""Read-only serving verification for the accepted HM-36 Reports V3 image."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

INDEX = "sha256:fd6bdada2472b5aeae0089e7bce300070eb2d228487d46bc25a9baafcb4033d4"
AMD64 = "sha256:6b98f394de376548ff31632d4e5d5bb69677cf2aa8aa13af14f1333b8cc9bfb2"
REPOSITORY = "485209667102.dkr.ecr.us-east-1.amazonaws.com/huellamap/reports-service"

spec = importlib.util.spec_from_file_location("qa_runtime", Path(__file__).with_name("verify-qa-runtime.py"))
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


def snapshot():
    aws = runtime.aws
    if aws("sts", "get-caller-identity")["Account"] != "485209667102":
        raise ValueError("Unexpected AWS account")
    cluster, name, container, groups = runtime.LIVE["reports-service"]
    marker = aws("ssm", "get-parameter", "--name",
                 "/huellamap/qa/compute/activation/reports-service")["Parameter"]
    if (marker["Type"], marker["Value"]) != ("String", "ecs"):
        raise ValueError("Reports compute activation is not ECS")
    response = aws("ecs", "describe-services", "--cluster", cluster, "--services", name)
    if response["failures"] or len(response["services"]) != 1:
        raise ValueError("Reports service is missing")
    service = response["services"][0]
    revision = service["taskDefinition"]
    definition = aws("ecs", "describe-task-definition", "--task-definition", revision)["taskDefinition"]
    images = [entry["image"] for entry in definition["containerDefinitions"] if entry["name"] == container]
    if images != [f"{REPOSITORY}@{INDEX}"]:
        raise ValueError("Reports task definition is not pinned to the accepted index")
    task_ids = aws("ecs", "list-tasks", "--cluster", cluster, "--service-name", name,
                   "--desired-status", "RUNNING")["taskArns"]
    tasks = []
    for offset in range(0, len(task_ids), 100):
        detail = aws("ecs", "describe-tasks", "--cluster", cluster, "--tasks", *task_ids[offset:offset + 100])
        if detail["failures"]:
            raise ValueError("Could not verify every Reports task")
        tasks.extend(detail["tasks"])
    digests = {entry.get("imageDigest") for task in tasks for entry in task["containers"]
               if entry["name"] == container}
    if len(digests) != 1 or not digests <= {INDEX, AMD64}:
        raise ValueError("A serving task differs from the accepted Reports artifact")
    runtime.require_replicas(service, tasks, container, next(iter(digests)))
    targets = runtime.serving_targets(service, tasks, container, groups)
    return {"requested_digest": INDEX, "running_digest": next(iter(digests)),
            "task_definition": revision, "task_arns": sorted(task_ids), "serving_routes": targets}


if __name__ == "__main__":
    try:
        record = snapshot()
    except Exception as error:
        sys.exit(f"Reports validation stopped: {type(error).__name__}")
    serialized = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    Path(sys.argv[1]).write_text(hashlib.sha256(serialized).hexdigest() + "\n", encoding="ascii")
