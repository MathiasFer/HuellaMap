#!/usr/bin/env python3
"""Temporary freeze of the QA deployment workflows that do not know the separated Terraform states (HM-57).

  status        what is enabled, what still runs and which code the branch qa has. It changes nothing
  on  --apply   disable the incompatible workflows. Without --apply it only shows what it would do
  off --apply   enable them again, only when the branch qa has the code with the separation

It needs gh and no AWS. It never touches the quality gates or the production workflows, nor any environment, secret or approval.
"""
import argparse
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import disposable  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def gh(*arguments):
    result = subprocess.run(["gh", *arguments], capture_output=True, text=True, encoding="utf-8")
    if result.returncode:
        raise SystemExit(f"gh failed: {result.stderr.strip()[:300]}")
    return result.stdout


def repository():
    origin = subprocess.run(["git", "-C", str(ROOT), "remote", "get-url", "origin"], capture_output=True, text=True, check=True).stdout
    found = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(\.git)?\s*$", origin)
    if not found:
        raise SystemExit("The origin of this repository is not in GitHub")
    return found[1]


def gates(states):
    if closed := [name for name in disposable.GATES if states.get(name) != "active"]:
        raise SystemExit("These quality gates are not active: " + ", ".join(closed))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("status", "on", "off"))
    parser.add_argument("--apply", action="store_true", help="Change the workflows. Without it nothing changes.")
    parser.add_argument("--migration-cancelled", action="store_true",
                        help='Only for "off": the separation was never applied, so the old code is still right.')
    args = parser.parse_args(argv)
    repo = repository()
    states, ready = disposable.workflow_states(gh, repo), disposable.qa_knows_the_separation(gh, repo)
    gates(states)
    enabled = [name for name in disposable.INCOMPATIBLE if states[name] == "active"]
    if args.action == "status":
        for name in disposable.INCOMPATIBLE:
            print(f"{name}: {states[name]}")
        print(f"quality gates: the {len(disposable.GATES)} are active")
        print("branch qa: " + ("it knows the separation" if ready else "it is older than the separation"))
        for address in disposable.running_deployments(gh, repo):
            print(f"not finished: {address}")
        print("FROZEN" if not enabled else "NOT FROZEN")
        return 0 if not enabled else 1
    if args.action == "on":
        names, verb, wanted = enabled, "disable", "disabled_manually"
    else:
        if not ready and not args.migration_cancelled:
            raise SystemExit("The branch qa is older than the separation. Promote dev to qa through its gates before ending the freeze")
        # Rollback was already disabled before the freeze, so this does not enable it.
        names, verb, wanted = [name for name in disposable.THAWED if states[name] != "active"], "enable", "active"
    if not names:
        print("Nothing to change")
    for name in names:
        print(f"{verb} {name}" + ("" if args.apply else " (not done: add --apply)"))
        if args.apply:
            gh("workflow", verb, name, "--repo", repo)
    if args.apply:
        states = disposable.workflow_states(gh, repo)
        gates(states)
        if wrong := [name for name in names if states[name] != wanted]:
            raise SystemExit("GitHub did not change: " + ", ".join(wrong))
        if args.action == "on" and (runs := disposable.running_deployments(gh, repo)):
            # Disabling a workflow does not stop what already started.
            raise SystemExit("Frozen, but these runs are not finished. Wait for them or cancel them before the separation:\n  " + "\n  ".join(runs))
        print("Done and confirmed by GitHub")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
