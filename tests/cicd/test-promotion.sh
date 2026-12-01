#!/usr/bin/env bash
# Unit tests for scripts/lib/promotion.sh: PR review verdict aggregation and
# the fail-closed production promotion gate (no network, no GitHub access).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../../scripts/lib/promotion.sh
source "$SCRIPT_DIR/../../scripts/lib/promotion.sh"

failures=0

pass() {
  echo "PASS: $1"
}

fail() {
  echo "FAIL: $1"
  failures=$((failures + 1))
}

verdict_is() {
  local description="$1"
  local expected="$2"
  local reviews="$3"
  local actual
  actual="$(printf '%s' "$reviews" | promotion_reviews_verdict)" || {
    fail "$description (verdict computation failed)"
    return 0
  }
  if [[ "$actual" == "$expected" ]]; then
    pass "$description"
  else
    fail "$description (expected $expected, got $actual)"
  fi
}

# --- promotion_reviews_verdict ------------------------------------------------
verdict_is "no reviews yields NONE" "NONE" ""

verdict_is "a single APPROVED yields APPROVED" "APPROVED" \
  "APPROVED alice

"

verdict_is "a single CHANGES_REQUESTED yields CHANGES_REQUESTED" "CHANGES_REQUESTED" \
  "CHANGES_REQUESTED alice

"

verdict_is "a single COMMENTED yields NONE" "NONE" \
  "COMMENTED alice

"

verdict_is "a single PENDING yields NONE" "NONE" \
  "PENDING alice

"

verdict_is "the latest state of one reviewer wins (APPROVED then CHANGES_REQUESTED)" \
  "CHANGES_REQUESTED" \
  "APPROVED alice
CHANGES_REQUESTED alice

"

verdict_is "the latest state of one reviewer wins (CHANGES_REQUESTED then APPROVED)" \
  "APPROVED" \
  "CHANGES_REQUESTED alice
APPROVED alice

"

verdict_is "one reviewer CHANGES_REQUESTED outweighs another APPROVED" \
  "CHANGES_REQUESTED" \
  "APPROVED alice
CHANGES_REQUESTED bob

"

verdict_is "two approvals yield APPROVED" "APPROVED" \
  "APPROVED alice
APPROVED bob

"

verdict_is "COMMENTED after APPROVED does not retract the approval" "APPROVED" \
  "APPROVED alice
COMMENTED alice

"

verdict_is "DISMISSED after APPROVED clears the approval" "NONE" \
  "APPROVED alice
DISMISSED alice

"

verdict_is "interleaved reviewers resolve per reviewer then aggregate" \
  "CHANGES_REQUESTED" \
  "APPROVED alice
CHANGES_REQUESTED bob
APPROVED alice
COMMENTED bob

"

verdict_is "a stale CHANGES_REQUESTED superseded by a later approval yields APPROVED" \
  "APPROVED" \
  "CHANGES_REQUESTED alice
COMMENTED bob
APPROVED alice

"

# --- promotion_gate_check -----------------------------------------------------
gate_passes() {
  local description="$1"
  shift
  if promotion_gate_check "$@" >/dev/null 2>&1; then
    pass "$description"
  else
    fail "$description"
  fi
}

gate_fails() {
  local description="$1"
  shift
  if promotion_gate_check "$@" >/dev/null 2>&1; then
    fail "$description (gate unexpectedly passed)"
  else
    pass "$description"
  fi
}

# gh api reports .base.ref/.head.ref as short branch names (prod, qa).
base=prod
head_ref=qa
sha_base="1111111111111111111111111111111111111111"
sha_head="2222222222222222222222222222222222222222"
sha_merge="3333333333333333333333333333333333333333"

gate_passes "a fully approved qa→prod promotion passes" \
  "$base" "$head_ref" true APPROVED "$sha_merge" "$sha_merge"

gate_fails "a non-prod base branch is rejected" \
  "refs/heads/dev" "$head_ref" true APPROVED "$sha_merge" "$sha_merge"

gate_fails "a non-qa head branch is rejected" \
  "$base" "refs/heads/dev" true APPROVED "$sha_merge" "$sha_merge"

gate_fails "an unmerged PR is rejected" \
  "$base" "$head_ref" false APPROVED "$sha_merge" "$sha_merge"

gate_fails "a missing verdict is rejected" \
  "$base" "$head_ref" true NONE "$sha_merge" "$sha_merge"

gate_fails "CHANGES_REQUESTED is rejected" \
  "$base" "$head_ref" true CHANGES_REQUESTED "$sha_merge" "$sha_merge"

gate_fails "a merge SHA different from the approved head SHA is rejected" \
  "$base" "$head_ref" true APPROVED "$sha_merge" "$sha_head"

gate_fails "a malformed merge SHA is rejected" \
  "$base" "$head_ref" true APPROVED "abc123" "abc123"

gate_fails "an uppercase SHA is rejected" \
  "$base" "$head_ref" true APPROVED \
  "AAAA333333333333333333333333333333333333" \
  "AAAA333333333333333333333333333333333333"

gate_fails "a missing target SHA is rejected" \
  "$base" "$head_ref" true APPROVED "$sha_merge" ""

if ((failures > 0)); then
  echo "$failures promotion assertion(s) failed."
  exit 1
fi

echo "All promotion assertions passed."
