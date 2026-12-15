#!/usr/bin/env python3
"""Account, Terraform stack and public host of each environment.

infrastructure/terraform/environments/targets.json is the only place to change when an environment moves to
another AWS account or to the clean-platform stack. The change is reviewed in Git like any other.

  python3 scripts/deployment_target.py <qa|prod> >> "$GITHUB_ENV"
"""
import json
from pathlib import Path
import re
import sys

TARGETS = Path(__file__).resolve().parents[1] / "infrastructure/terraform/environments/targets.json"
# stack: (variables file, backend file, variable that receives the release digests)
STACKS = {
    "platform": ("env.tfvars", "backend.hcl", "qa_release_images"),
    "clean-platform": ("clean-platform.tfvars", "clean-platform.backend.hcl", "release_images"),
}


def load(environment, path=TARGETS):
    targets = json.loads(Path(path).read_text(encoding="utf-8"))
    if set(targets) != {"qa", "prod"} or environment not in targets:
        raise ValueError("Expected exactly the qa and prod targets")
    if len({target["account_id"] for target in targets.values()}) != 2:
        raise ValueError("QA and PROD must use different accounts")
    target = targets[environment]
    if (set(target) != {"account_id", "stack", "public_host"} or target["stack"] not in STACKS
            or not re.fullmatch(r"[0-9]{12}", target["account_id"])
            or not re.fullmatch(r"([a-z0-9-]+(\.[a-z0-9-]+)+)?", target["public_host"])):
        raise ValueError(f"Invalid {environment} target")
    return target


def workflow_environment(environment, path=TARGETS):
    target = load(environment, path)
    variables, backend, images = STACKS[target["stack"]]
    host = target["public_host"]
    return {
        "DEPLOYMENT_STACK": target["stack"],
        "EXPECTED_ACCOUNT_ID": target["account_id"],
        "FRONTEND_BUCKET": f"huellamap-frontend-{environment}-{target['account_id']}",
        "PUBLIC_HOST": host,
        "PUBLIC_URL": f"https://{host}" if host else "",
        "TF_STACK_DIR": f"infrastructure/terraform/stacks/{target['stack']}",
        "TF_VARIABLES_FILE": f"../../environments/{environment}/{variables}",
        "TF_BACKEND_FILE": f"../../environments/{environment}/{backend}",
        "TF_IMAGES_VARIABLE": images,
    }


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    for key, value in workflow_environment(sys.argv[1]).items():
        print(f"{key}={value}")
