"""Summarize a full Terraform plan without printing resource values."""
import argparse
import json
import sys


def unauthorized(plan, approved):
    changed = {row["address"]: tuple(row["change"]["actions"])
               for row in plan.get("resource_changes", [])
               if row["mode"] == "managed" and row["change"]["actions"] != ["no-op"]}
    return {address: actions for address, actions in changed.items()
            if "delete" in actions or tuple(approved.get(address, [])) != actions}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow", type=json.loads, default={},
                        help="Reviewed map of exact addresses to actions. Deletion is always rejected.")
    args = parser.parse_args()
    plan = json.load(sys.stdin)
    if plan.get("errored") or plan.get("complete") is not True:
        raise SystemExit("Terraform plan is incomplete or errored")
    drift = {row["address"]: row["change"]["actions"] for row in plan.get("resource_drift", [])
             if row["change"]["actions"] != ["no-op"]}
    for address, actions in sorted(drift.items()):
        print(f"Observed Terraform drift {address}: {'/'.join(actions)}", file=sys.stderr)
    rejected = unauthorized(plan, args.allow)
    for address, actions in sorted(rejected.items()):
        print(f"Unexpected Terraform action {address}: {'/'.join(actions)}", file=sys.stderr)
    return bool(rejected or drift)


if __name__ == "__main__":
    sys.exit(main())
