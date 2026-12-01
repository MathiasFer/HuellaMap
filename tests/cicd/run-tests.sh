#!/usr/bin/env bash
# Aggregates the HuellaMap CI/CD bash test files.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

failures=0

run_suite() {
  local name="$1"
  local path="$2"
  echo "=== $name ==="
  if bash "$path"; then
    echo "=== $name: PASS ==="
  else
    echo "=== $name: FAIL ==="
    failures=$((failures + 1))
  fi
}

run_suite "account-guard" "$SCRIPT_DIR/test-account-guard.sh"
run_suite "release" "$SCRIPT_DIR/test-release.sh"
run_suite "promotion" "$SCRIPT_DIR/test-promotion.sh"
run_suite "deploy-services" "$SCRIPT_DIR/test-deploy-services.sh"
run_suite "ssm-connectivity" "$SCRIPT_DIR/test-ssm-connectivity.sh"
run_suite "nginx-config" "$SCRIPT_DIR/test-nginx-config.sh"

if ((failures > 0)); then
  echo "$failures test file(s) failed."
  exit 1
fi

echo "All bash test files passed."
