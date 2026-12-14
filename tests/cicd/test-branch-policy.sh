#!/usr/bin/env bash
# Offline cases for scripts/branch-policy.sh.
set -uo pipefail
POLICY="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../scripts/branch-policy.sh"
failures=0

# check <accept|reject> <source> <target> <title> [authorized release] [source repository]
check() {
  local got=reject
  if SOURCE="$2" TARGET="$3" PR_TITLE="$4" AUTHORIZED_RELEASE="${5:-}" SOURCE_REPO="${6:-o/r}" TARGET_REPO=o/r \
    bash "$POLICY" >/dev/null 2>&1; then got=accept; fi
  if [[ "$got" == "$1" ]]; then echo "PASS: $1 $2 -> $3 [$4]"; else echo "FAIL: expected $1: $2 -> $3 [$4]"; failures=$((failures + 1)); fi
}

check accept feature/HM-14-task dev "HM-14: Add a task"
check reject feature/HM-14-task dev "HM-15: Other issue"
check reject feature/HM-14-task dev "HM-14: "
check reject feature/HM-14-task dev "HM-140: Longer issue"
check reject feature/task dev "feat: No issue"
check reject feature/HM-0-task dev "HM-0: Invalid issue"
for type in fix docs maintenance; do
  check accept "$type/HM-38-task" dev "HM-38: With its issue"
  check reject "$type/HM-38-task" dev "fix: Issue key missing"
  check accept "$type/short-task" dev "$type: Without an issue"
  check reject "$type/short-task" dev "Without a type"
  check reject "$type/hm-38-task" dev "$type: Lowercase issue"
  check reject "$type/Bad_Name" dev "$type: Bad name"
  check reject "$type/short-task" qa "$type: Skips dev"
  check reject "$type/short-task" prod "$type: Skips qa"
done
check accept maintenance/cicd-optimization dev "ci(qa): With a scope"
check reject fix/short-task dev "feat: Features need an issue"
check reject fix/short-task dev "fix:"
check reject main dev "fix: Unknown branch"
check accept dev qa "Any title"
check reject qa dev "Any title"
check accept qa prod "Any title"
check reject dev prod "Any title"
increment=release/prod-01-identity
check accept "$increment" prod "PROD 01: Identity" "$increment"
check reject "$increment" prod "PROD 01: Identity"
check reject "$increment" prod "PROD 01: Identity" release/prod-02-reports
check reject "$increment" prod "PROD 02: Wrong number" "$increment"
check reject "$increment" prod "PROD 01: " "$increment"
check reject "$increment" dev "PROD 01: Identity" "$increment"
check reject "$increment" qa "PROD 01: Identity" "$increment"
check reject release/identity prod "PROD 01: Identity" release/identity
check reject feature/HM-14-task dev "HM-14: From a fork" "" fork/r
# The title is data: it must never be executed.
check accept fix/short-task dev 'fix: $(exit 9) `exit 9` "quoted"'

((failures == 0)) || { echo "$failures branch policy case(s) failed."; exit 1; }
echo "All branch policy cases passed."
