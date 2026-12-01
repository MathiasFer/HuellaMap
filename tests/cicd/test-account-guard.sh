#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../../scripts/lib/account-guard.sh
source "$SCRIPT_DIR/../../scripts/lib/account-guard.sh"

failures=0

pass() {
  echo "PASS: $1"
}

fail() {
  echo "FAIL: $1"
  failures=$((failures + 1))
}

if assert_expected_account "111122223333" "111122223333" "test" >/dev/null; then
  pass "matching account passes"
else
  fail "matching account passes"
fi

if assert_expected_account "485209667102" "485209667102" "qa" >/dev/null; then
  pass "matching account passes with environment context"
else
  fail "matching account passes with environment context"
fi

if assert_expected_account "111122223333" "444455556666" "test" 2>/dev/null; then
  fail "mismatched account must fail"
else
  pass "mismatched account fails"
fi

if assert_expected_account "" "111122223333" "test" 2>/dev/null; then
  fail "empty expected account must fail"
else
  pass "empty expected account fails"
fi

if assert_expected_account "111122223333" "" "test" 2>/dev/null; then
  fail "empty actual account must fail"
else
  pass "empty actual account fails"
fi

message="$(assert_expected_account "111122223333" "444455556666" "test" 2>&1 || true)"
if [[ "$message" == *"mismatch"* && "$message" == *"444455556666"* && "$message" == *"111122223333"* ]]; then
  pass "mismatch message names both accounts"
else
  fail "mismatch message names both accounts (got: $message)"
fi

if ((failures > 0)); then
  echo "$failures account-guard assertion(s) failed."
  exit 1
fi

echo "All account-guard assertions passed."
