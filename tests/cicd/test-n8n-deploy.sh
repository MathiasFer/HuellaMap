#!/usr/bin/env bash
# Offline validation of the HM-37 n8n deployment interfaces.
# No AWS credentials, Docker daemon or network access are required.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DEPLOY="$REPO_ROOT/scripts/deploy-n8n.sh"
REMOTE="$REPO_ROOT/scripts/n8n-remote.sh"
COMPOSE="$REPO_ROOT/automation/n8n/compose.yaml"
WORKFLOW="$REPO_ROOT/automation/n8n/huellamap-report-webhook.json"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

pass() {
  echo "  ok: $*"
}

for script in "$DEPLOY" "$REMOTE"; do
  [[ -f "$script" ]] || fail "missing script $script"
  bash -n "$script"
done
pass "deployment scripts pass bash -n"

for env in qa prod; do
  config="$REPO_ROOT/automation/n8n/environments/$env.env"
  [[ -f "$config" ]] || fail "missing environment config $config"
  for key in N8N_ENVIRONMENT N8N_SSM_PREFIX N8N_IMAGE N8N_DATA_DIR N8N_COMPOSE_DIR N8N_WORKFLOW_ID N8N_CREDENTIAL_ID; do
    grep -Eq "^${key}=" "$config" || fail "$config is missing $key"
  done
  grep -Eq "^N8N_SSM_PREFIX=/huellamap/${env}/automation$" "$config" ||
    fail "$config must use the ${env} automation SSM prefix"
  if grep -Eq '^(N8N_ENCRYPTION_KEY|N8N_WEBHOOK_SECRET)=' "$config"; then
    fail "$config must not contain secret values"
  fi
done
pass "qa/prod configuration is externalized and secret-free"

compose_defaults="$(cat "$COMPOSE")"
for token in '${N8N_IMAGE:-' 'restart: unless-stopped' '${N8N_DATA_DIR:-' '/home/node/.n8n'; do
  grep -Fq -- "$token" <<<"$compose_defaults" || fail "compose file is missing $token"
done
pass "compose file has CI-safe defaults and a persistent n8n volume"

remote_body="$(cat "$REMOTE")"
for forbidden in 'down -v' '--force-recreate' 'docker compose down'; do
  if grep -Fq -- "$forbidden" <<<"$remote_body"; then
    fail "host script must not run '$forbidden'"
  fi
done
for required in 'N8N_HEALTH_TIMEOUT_SECONDS' 'N8N_HEALTH_RETRY_INTERVAL_SECONDS' 'import:credentials' 'import:workflow' 'update:workflow'; do
  grep -Fq -- "$required" <<<"$remote_body" || fail "host script is missing $required"
done
pass "host script preserves state and imports workflows idempotently"

qa_plan="$(bash "$DEPLOY" --environment qa --mode all --dry-run)"
grep -Fq 'SSM prefix       : /huellamap/qa/automation' <<<"$qa_plan" || fail "qa dry-run has the wrong SSM prefix"
grep -Fq 'instance tag     : Name=huellamap-qa-data' <<<"$qa_plan" || fail "qa dry-run has the wrong instance tag"
grep -Eq 'image            : n8nio/n8n:1[.]123[.]104@sha256:[0-9a-f]{64}$' <<<"$qa_plan" || fail "qa dry-run has the wrong image"

prod_plan="$(bash "$DEPLOY" --environment prod --mode all --dry-run)"
grep -Fq 'SSM prefix       : /huellamap/prod/automation' <<<"$prod_plan" || fail "prod dry-run has the wrong SSM prefix"
grep -Fq 'instance tag     : Name=huellamap-prod-data' <<<"$prod_plan" || fail "prod dry-run has the wrong instance tag"
grep -Fq 'account          : 911352156609' <<<"$prod_plan" || fail "prod dry-run has the wrong account"
pass "dry-run resolves the same scripts for qa and prod with different config"

if bash "$DEPLOY" --environment staging --dry-run >/dev/null 2>&1; then
  fail "deploy script accepted an invalid environment"
fi
if bash "$DEPLOY" --environment qa --mode bogus --dry-run >/dev/null 2>&1; then
  fail "deploy script accepted an invalid mode"
fi
if bash "$REMOTE" --environment staging --mode verify >/dev/null 2>&1; then
  fail "host script accepted an invalid environment"
fi
if bash "$REMOTE" --environment qa --mode bogus >/dev/null 2>&1; then
  fail "host script accepted an invalid mode"
fi
if bash "$DEPLOY" --environment qa --wait-timeout 99999 --dry-run >/dev/null 2>&1; then
  fail "deploy script accepted an unbounded timeout"
fi
config="$(mktemp)"
trap 'rm -f "$config"' EXIT
printf '%s\n' 'N8N_ENVIRONMENT=qa' 'N8N_SSM_PREFIX=/huellamap/prod/automation' >"$config"
if bash "$DEPLOY" --environment qa --config-file "$config" --dry-run >/dev/null 2>&1 ||
   bash "$REMOTE" --environment qa --config-file "$config" --mode verify >/dev/null 2>&1; then
  fail "deploy script accepted an SSM prefix from another environment"
fi
pass "invalid environments, modes, timeouts and SSM prefixes are rejected before any AWS call"

if command -v node >/dev/null 2>&1; then
  node "$REPO_ROOT/automation/n8n/validate-workflow.mjs" >/dev/null ||
    fail "workflow validation failed"
  pass "workflow validation runs without AWS credentials"
else
  echo "  skip: node not available for workflow validation"
fi

echo "PASS: n8n deployment interfaces are reproducible, environment-scoped and idempotent."
