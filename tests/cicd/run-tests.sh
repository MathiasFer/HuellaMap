#!/usr/bin/env bash
# Aggregates the HuellaMap CI/CD bash test files.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

failures=0

run_suite() {
  local name="$1"
  local path="$2"
  local runner="bash"
  case "$path" in
    *.py) runner="python3" ;;
  esac
  echo "=== $name ==="
  if "$runner" "$path"; then
    echo "=== $name: PASS ==="
  else
    echo "=== $name: FAIL ==="
    failures=$((failures + 1))
  fi
}

run_suite "account-guard" "$SCRIPT_DIR/test-account-guard.sh"
run_suite "deployment-target" "$SCRIPT_DIR/test-deployment-target.py"
run_suite "bootstrap-github-environments" "$SCRIPT_DIR/test-bootstrap-github-environments.py"
run_suite "bootstrap-secrets" "$SCRIPT_DIR/test-bootstrap-secrets.py"
run_suite "clean-account" "$SCRIPT_DIR/test-clean-account.py"
run_suite "validate-reconstruction" "$SCRIPT_DIR/test-validate-reconstruction.py"
run_suite "qa-deployment-freeze" "$SCRIPT_DIR/test-qa-deployment-freeze.py"
run_suite "qa-live-checks" "$SCRIPT_DIR/test-qa-live-checks.py"
run_suite "qa-observability" "$SCRIPT_DIR/test-qa-observability.py"
run_suite "database-bootstrap" "$SCRIPT_DIR/test-database-bootstrap.sh"
run_suite "data-messaging" "$SCRIPT_DIR/test-data-messaging.sh"
run_suite "supabase-backup" "$SCRIPT_DIR/test-supabase-backup.sh"
run_suite "park-seed-events" "$SCRIPT_DIR/test-park-seed-events.py"
run_suite "run-database-bootstrap" "$SCRIPT_DIR/test-run-database-bootstrap.py"
run_suite "realm-reconcile" "$SCRIPT_DIR/test-realm-reconcile.sh"
run_suite "storage-broker-session" "$SCRIPT_DIR/test-storage-broker-session.py"
run_suite "web-image" "$SCRIPT_DIR/test-web-image.py"
run_suite "release" "$SCRIPT_DIR/test-release.sh"
run_suite "promotion" "$SCRIPT_DIR/test-promotion.sh"
run_suite "branch-policy" "$SCRIPT_DIR/test-branch-policy.sh"
run_suite "deploy-services" "$SCRIPT_DIR/test-deploy-services.sh"
run_suite "rds-activation" "$SCRIPT_DIR/test-rds-activation.sh"
run_suite "rds-activation-publisher" "$SCRIPT_DIR/test-rds-activation-publisher.py"
run_suite "rds-gate1-recovery" "$SCRIPT_DIR/test-rds-gate1-recovery.py"
run_suite "ssm-connectivity" "$SCRIPT_DIR/test-ssm-connectivity.sh"
run_suite "nginx-config" "$SCRIPT_DIR/test-nginx-config.sh"
run_suite "n8n-deploy" "$SCRIPT_DIR/test-n8n-deploy.sh"
run_suite "reports-migration" "$SCRIPT_DIR/test-reports-migration.py"

if ((failures > 0)); then
  echo "$failures test file(s) failed."
  exit 1
fi

echo "All bash test files passed."
