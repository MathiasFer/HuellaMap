#!/usr/bin/env python3
"""Compare the GitHub environments of the repository with the list that the workflows need.

By default it only reports. With --apply it creates the missing environments, already protected. It never
changes an existing environment and never reads or writes a secret value: use
scripts/refresh-aws-credentials.ps1 and `gh secret set` for those.
"""
import argparse
import json
import subprocess

AWS = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")
# branch: only branch that can use the environment. reviewed: a person other than the author approves every job.
ENVIRONMENTS = {
    "qa": {
        "branch": "qa", "reviewed": False,
        "secrets": (*AWS, "QA_E2E_USER_A_USERNAME", "QA_E2E_USER_A_PASSWORD", "QA_E2E_USER_B_USERNAME",
                    "QA_E2E_USER_B_PASSWORD", "QA_E2E_ORG_USERNAME", "QA_E2E_ORG_PASSWORD"),
        "variables": ("PROJECTION_RDS_CA_SHA256", "QA_ECS_BINDINGS", "QA_TERRAFORM_PLAN_FINGERPRINT",
                      "QA_TERRAFORM_PLAN_PUBLIC_KEY", "QA_CLEAN_TFVARS_JSON"),
    },
    "qa-terraform-apply": {
        "branch": "qa", "reviewed": True,
        "secrets": ("QA_TERRAFORM_PLAN_PRIVATE_KEY", "QA_TF_APPLY_ACCESS_KEY_ID", "QA_TF_APPLY_SECRET_ACCESS_KEY",
                    "QA_TF_APPLY_SESSION_TOKEN"),
        "variables": ("QA_ECS_BINDINGS", "QA_CLEAN_TFVARS_JSON"),
    },
    # Read-only QA credentials for the PROD promotion, which runs on the prod branch.
    "qa-promotion-read": {
        "branch": "prod", "reviewed": False,
        "secrets": tuple(f"QA_PROMOTION_READ_{name}" for name in AWS),
        "variables": (),
    },
    "prod": {
        "branch": "prod", "reviewed": True, "secrets": AWS,
        "variables": ("PROD_ECS_BINDINGS", "PROD_CLEAN_TFVARS_JSON", "PROD_TERRAFORM_PLAN_PUBLIC_KEY",
                      "PROD_TERRAFORM_PLAN_FINGERPRINT"),
    },
    "prod-terraform-apply": {
        "branch": "prod", "reviewed": True,
        "secrets": ("PROD_TERRAFORM_PLAN_PRIVATE_KEY", "PROD_TF_APPLY_ACCESS_KEY_ID",
                    "PROD_TF_APPLY_SECRET_ACCESS_KEY", "PROD_TF_APPLY_SESSION_TOKEN"),
        "variables": ("PROD_ECS_BINDINGS", "PROD_CLEAN_TFVARS_JSON"),
    },
}
# Switches that are normally unset, so a missing value is not reported.
OPTIONAL_VARIABLES = {"QA_LIVE_INTEGRATION_E2E"}


def gh(*args, body=None):
    result = subprocess.run(["gh", "api", *args, *(("--input", "-") if body is not None else ())],
                            input=None if body is None else json.dumps(body), capture_output=True, text=True,
                            timeout=60, check=False)
    if result.returncode:
        raise SystemExit(f"GitHub operation failed: {' '.join(args)}")
    return json.loads(result.stdout or "{}")


def create(repository, name, expected, reviewer):
    path = f"repos/{repository}/environments/{name}"
    gh("--method", "PUT", path, body={
        "prevent_self_review": expected["reviewed"],
        "reviewers": [{"type": "User", "id": reviewer}] if expected["reviewed"] else None,
        "deployment_branch_policy": {"protected_branches": False, "custom_branch_policies": True},
    })
    gh("--method", "POST", f"{path}/deployment-branch-policies", body={"name": expected["branch"]})


def problems(repository, name, expected, current):
    path = f"repos/{repository}/environments/{name}"
    found = []
    if not (current.get("deployment_branch_policy") or {}).get("custom_branch_policies"):
        found.append("any branch can use it")
    else:
        rows = gh(f"{path}/deployment-branch-policies?per_page=100")["branch_policies"]
        if {row["name"] for row in rows} != {expected["branch"]}:
            found.append(f"only the {expected['branch']} branch should use it")
    reviews = [rule for rule in current["protection_rules"] if rule["type"] == "required_reviewers"]
    if expected["reviewed"] and not any(rule.get("reviewers") and rule.get("prevent_self_review") for rule in reviews):
        found.append("needs a reviewer and self-review prevention")
    for kind in ("secrets", "variables"):
        present = {row["name"] for row in gh(f"{path}/{kind}?per_page=100")[kind]}
        found += [f"missing {kind[:-1]} {item}" for item in expected[kind] if item not in present]
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repository", required=True, metavar="OWNER/NAME")
    parser.add_argument("--reviewer", metavar="LOGIN", help="Person who approves the reviewed environments.")
    parser.add_argument("--apply", action="store_true", help="Create the missing environments.")
    args = parser.parse_args(argv)

    current = {row["name"]: row for row in gh(f"repos/{args.repository}/environments?per_page=100")["environments"]}
    missing = [name for name in ENVIRONMENTS if name not in current]
    if args.apply and missing:
        reviewer = None
        if any(ENVIRONMENTS[name]["reviewed"] for name in missing):
            if not args.reviewer:
                raise SystemExit("--reviewer is required to create a reviewed environment")
            reviewer = gh(f"users/{args.reviewer}")["id"]
        for name in missing:
            create(args.repository, name, ENVIRONMENTS[name], reviewer)
            print(f"{name}: created")
        current = {row["name"]: row for row in gh(f"repos/{args.repository}/environments?per_page=100")["environments"]}

    complete = True
    for name, expected in ENVIRONMENTS.items():
        found = problems(args.repository, name, expected, current[name]) if name in current else ["does not exist"]
        complete = complete and not found
        print(f"{name}: " + ("ready" if not found else "; ".join(found)))
    return 0 if complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
