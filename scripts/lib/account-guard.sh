#!/usr/bin/env bash
# Shared AWS account guard helpers for HuellaMap CI/CD workflows.

# assert_expected_account <expected_account_id> <actual_account_id> [context]
assert_expected_account() {
  local expected="${1:-}"
  local actual="${2:-}"
  local context="${3:-aws}"

  if [[ -z "${expected}" || -z "${actual}" ]]; then
    echo "::error::[${context}] AWS account id is empty (expected='${expected}', actual='${actual}')." >&2
    return 1
  fi

  if [[ "${actual}" != "${expected}" ]]; then
    echo "::error::[${context}] AWS account mismatch: credentials belong to '${actual}' but '${expected}' is required. Renew the AWS Academy credentials and refresh the environment secrets." >&2
    return 1
  fi

  echo "[${context}] AWS account guard passed: ${actual}"
}

# verify_aws_account <expected_account_id> [context]
# Resolves the caller identity through the default AWS credential chain and
# fails closed when it does not match the expected account.
verify_aws_account() {
  local expected="${1:-}"
  local context="${2:-aws}"
  local actual

  if ! actual="$(aws sts get-caller-identity --query Account --output text 2>/dev/null)"; then
    echo "::error::[${context}] Unable to resolve the AWS caller identity. Credentials are missing or expired." >&2
    return 1
  fi

  actual="$(printf '%s' "${actual}" | tr -d '[:space:]')"
  assert_expected_account "${expected}" "${actual}" "${context}"
}
