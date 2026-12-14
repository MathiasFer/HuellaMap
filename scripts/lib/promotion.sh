#!/usr/bin/env bash
# Production promotion gate helpers for HuellaMap CI/CD workflows.
#
# Requirements: python3 (available on GitHub-hosted Ubuntu runners and Amazon
# Linux 2023). Deliberately jq-free so the same code runs everywhere.
#
# The gate is fail-closed: every condition must hold or the promotion aborts
# before any Production secret or artifact is touched.

# --- Review verdict -----------------------------------------------------------
#
# promotion_reviews_verdict
#
# Reads one "<STATE> <LOGIN>" line per review from stdin (the output shape of
# `gh api repos/{owner}/{repo}/pulls/{n}/reviews --jq '.[] | "\(.state) \(.user.login)"'`).
# Reviews arrive in chronological order. Only each reviewer's effective state
# counts: a later APPROVED/CHANGES_REQUESTED review replaces the earlier one,
# DISMISSED clears the reviewer's vote, and COMMENTED/PENDING reviews never
# change it (matching GitHub's required-review semantics).
#
# Prints exactly one verdict: APPROVED, CHANGES_REQUESTED or NONE.
promotion_reviews_verdict() {
  python3 -c '
import sys

votes = {}
for raw in sys.stdin:
    parts = raw.strip().split(None, 1)
    if len(parts) != 2:
        continue
    state, login = parts[0], parts[1]
    if state in ("APPROVED", "CHANGES_REQUESTED"):
        votes[login] = state
    elif state == "DISMISSED":
        votes.pop(login, None)
    # COMMENTED and PENDING never change a reviewer'"'"'s effective vote.

if any(state == "CHANGES_REQUESTED" for state in votes.values()):
    print("CHANGES_REQUESTED")
elif any(state == "APPROVED" for state in votes.values()):
    print("APPROVED")
else:
    print("NONE")
'
}

# --- Protected environment ----------------------------------------------------
#
# promotion_environment_check
#
# Reads the GitHub environment document from stdin. Fails unless deployments need a reviewer
# other than the person who started them and only selected branches may use the environment.
promotion_environment_check() {
  python3 -c '
import json, sys

try:
    environment = json.load(sys.stdin)
    reviews = [rule for rule in environment["protection_rules"] if rule["type"] == "required_reviewers"]
    protected = (environment["name"] == "prod" and environment["deployment_branch_policy"] is not None
                 and any(rule["reviewers"] and rule["prevent_self_review"] is True for rule in reviews))
except (ValueError, KeyError, TypeError):
    protected = False
if not protected:
    sys.exit("::error::Environment prod must exist with a required reviewer, self-review prevention and "
             "restricted deployment branches; promotion fails closed.")
'
}

# --- Promotion gate -----------------------------------------------------------
#
# promotion_gate_check <base_ref> <head_ref> <merged> <verdict> <merge_commit_sha> <target_sha>
#
# Verifies that the commit triggering the Production workflow is the merge
# commit of an APPROVED, merged pull request from qa into prod:
#   - base_ref is the PR base branch, must be "prod"
#   - head_ref is the PR head branch, must be "qa"
#   - merged is the PR merged flag, must be "true"
#   - verdict is the effective review verdict, must be "APPROVED"
#   - merge_commit_sha is the PR merge commit SHA
#   - target_sha is the commit the workflow is running on (GITHUB_SHA)
#
# merge_commit_sha must equal target_sha, so workflow_dispatch on any other
# commit cannot bypass the approved pull request. All comparisons are exact.
promotion_gate_check() {
  local base_ref="${1:-}"
  local head_ref="${2:-}"
  local merged="${3:-}"
  local verdict="${4:-}"
  local merge_commit_sha="${5:-}"
  local target_sha="${6:-}"

  if [[ ! "${target_sha}" =~ ^[0-9a-f]{40}$ ]]; then
    echo "::error::Promotion gate: workflow commit must be a full 40-character SHA (got '${target_sha}')." >&2
    return 1
  fi
  if [[ ! "${merge_commit_sha}" =~ ^[0-9a-f]{40}$ ]]; then
    echo "::error::Promotion gate: pull request merge commit must be a full 40-character SHA (got '${merge_commit_sha}')." >&2
    return 1
  fi
  if [[ "${merge_commit_sha}" != "${target_sha}" ]]; then
    echo "::error::Promotion gate: merge commit ${merge_commit_sha} does not match the workflow commit ${target_sha}; workflow_dispatch cannot bypass the approved pull request." >&2
    return 1
  fi
  if [[ "${base_ref}" != "prod" ]]; then
    echo "::error::Promotion gate: pull request base must be 'prod' (got '${base_ref}')." >&2
    return 1
  fi
  if [[ "${head_ref}" != "qa" ]]; then
    echo "::error::Promotion gate: pull request head must be 'qa' (got '${head_ref}')." >&2
    return 1
  fi
  if [[ "${merged}" != "true" ]]; then
    echo "::error::Promotion gate: pull request is not merged; promotion fails closed." >&2
    return 1
  fi
  if [[ "${verdict}" != "APPROVED" ]]; then
    echo "::error::Promotion gate: review verdict must be APPROVED (got '${verdict}'); promotion fails closed." >&2
    return 1
  fi

  echo "Promotion gate passed: merged qa -> prod pull request at ${target_sha} with APPROVED reviews."
}
