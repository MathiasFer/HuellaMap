#!/usr/bin/env bash
# Failure-path tests for the durable per-service RDS activation contract.
# These tests use a stubbed AWS CLI and a local file:// CA bundle so they never
# read real parameters or contact AWS.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

failures=0
pass() { echo "PASS: $1"; }
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }

region="us-east-1"
export RDS_CA_URL="file://$tmp/ca.pem"
printf '%s\n' '-----BEGIN CERTIFICATE-----' 'c3ludGhldGlj' '-----END CERTIFICATE-----' >"$tmp/ca.pem"
ca_sha="$(sha256sum "$tmp/ca.pem" | awk '{print $1}')"
password="$(printf '%064d' 0 | tr '0' 'a')"

# shellcheck source=../../scripts/lib/release.sh
source "$REPO_ROOT/scripts/lib/release.sh"

stub_bin="$tmp/bin"
mkdir -p "$stub_bin"
cat >"$stub_bin/aws" <<'STUB'
#!/usr/bin/env bash
name=""
for ((i = 1; i <= $#; i++)); do
  if [[ "${!i}" == "--name" ]]; then
    j=$((i + 1))
    name="${!j}"
  fi
done
case "$name" in
  */rds/activation/*)
    case "${STUB_ACTIVATION_MODE:-absent}" in
      absent) echo "An error occurred (ParameterNotFound)" >&2; exit 254 ;;
      error) echo "An error occurred (AccessDenied)" >&2; exit 254 ;;
      present) cat "$STUB_ACTIVATION_FILE"; exit 0 ;;
    esac
    ;;
  */DB_PASSWORD)
    case "${STUB_PASSWORD_MODE:-ok}" in
      error) echo "An error occurred (AccessDenied)" >&2; exit 254 ;;
      malformed) printf 'short\n'; exit 0 ;;
      *) printf '%s\n' "$STUB_PASSWORD"; exit 0 ;;
    esac
    ;;
esac
exit 1
STUB
chmod +x "$stub_bin/aws"
export PATH="$stub_bin:$PATH"

write_document() {
  local service="$1" purpose="$2" database="$3" role="$4" url_key="$5" user_key="$6" pass_key="$7" prefix="$8"
  cat >"$STUB_ACTIVATION_FILE" <<JSON
{
  "schema": 1,
  "service": "$service",
  "purpose": "$purpose",
  "database": "$database",
  "password_parameter": "/huellamap/qa/rds/$purpose/$database/DB_PASSWORD",
  "ca_url": "$RDS_CA_URL",
  "ca_sha256": "$ca_sha",
  "override": {
    "services": {
      "$service": {
        "environment": {
          "$url_key": "jdbc:postgresql://rds.example:5432/$role?sslmode=verify-full&sslrootcert=/run/huellamap/rds-ca.pem&connectTimeout=5",
          "$user_key": "$role",
          "$pass_key": "\${${prefix}_DB_PASSWORD:?pass the service-specific SecureString to Compose}"
        },
        "volumes": [
          {"type": "bind", "source": "\${${prefix}_CA_FILE:?stage the RDS CA bundle}", "target": "/run/huellamap/rds-ca.pem", "read_only": true}
        ]
      }
    }
  }
}
JSON
}

expect_status() {
  local expected="$1" description="$2"
  shift 2
  rds_activation_prepare "$@" >"$tmp/last-prepare.log" 2>&1
  local actual=$?
  if [[ "$actual" == "$expected" ]]; then
    pass "$description"
  else
    fail "$description (expected $expected, got $actual)"
    sed 's/^/  /' "$tmp/last-prepare.log" >&2 || true
  fi
}

export STUB_ACTIVATION_FILE="$tmp/identity-pilot.json"
write_document identity-service pilot keycloak keycloak_pilot KC_DB_URL KC_DB_USERNAME KC_DB_PASSWORD HM36_RDS_IDENTITY_SERVICE

STUB_ACTIVATION_MODE=absent expect_status 1 "an absent activation marker is inactive" qa identity-service "$tmp/runtime"
STUB_ACTIVATION_MODE=error expect_status 2 "an unreadable activation marker aborts instead of falling back" qa identity-service "$tmp/runtime"
STUB_ACTIVATION_MODE=present STUB_PASSWORD="$password" expect_status 0 \
  "a valid pilot activation prepares the override" qa identity-service "$tmp/runtime"

if [[ -f "$RDS_ACTIVATION_OVERRIDE" ]] && grep -q 'keycloak_pilot' "$RDS_ACTIVATION_OVERRIDE"; then
  pass "the prepared override targets the activated service"
else
  fail "the prepared override targets the activated service"
fi
if [[ "${HM36_RDS_IDENTITY_SERVICE_DB_PASSWORD:-}" == "$password" ]]; then
  pass "the prepared activation exports the SecureString value to Compose"
else
  fail "the prepared activation exports the SecureString value to Compose"
fi
if [[ -f "${HM36_RDS_IDENTITY_SERVICE_CA_FILE:-}" ]] &&
  cmp -s "$tmp/ca.pem" "$HM36_RDS_IDENTITY_SERVICE_CA_FILE"; then
  pass "the prepared activation materializes the pinned CA bundle"
else
  fail "the prepared activation materializes the pinned CA bundle"
fi

cp "$STUB_ACTIVATION_FILE" "$tmp/bad-sha.json"
python3 - "$tmp/bad-sha.json" <<'PY'
import json, sys
path = sys.argv[1]
document = json.load(open(path, encoding="utf-8"))
document["ca_sha256"] = "0" * 64
open(path, "w", encoding="utf-8").write(json.dumps(document))
PY
export STUB_ACTIVATION_FILE="$tmp/bad-sha.json"
STUB_ACTIVATION_MODE=present STUB_PASSWORD="$password" expect_status 2 \
  "a mismatched CA fingerprint aborts" qa identity-service "$tmp/runtime"

export STUB_ACTIVATION_FILE="$tmp/identity-pilot.json"
STUB_ACTIVATION_MODE=present STUB_PASSWORD_MODE=malformed expect_status 2 \
  "a malformed activation password aborts" qa identity-service "$tmp/runtime"

STUB_ACTIVATION_MODE=present STUB_PASSWORD="$password" expect_status 2 \
  "an activation marker for another service aborts" qa reports-service "$tmp/runtime"

export STUB_ACTIVATION_FILE="$tmp/reports-cutover.json"
write_document reports-service cutover reports reports REPORTS_DB_URL REPORTS_DB_USER REPORTS_DB_PASSWORD HM36_RDS_REPORTS_SERVICE
python3 - "$STUB_ACTIVATION_FILE" <<'PY'
import json, sys
path = sys.argv[1]
document = json.load(open(path, encoding="utf-8"))
environment = document["override"]["services"]["reports-service"]["environment"]
environment.update({
    "SPRING_FLYWAY_ENABLED": "false",
    "N8N_ENABLED": "false",
    "HUELLAMAP_EVENTS_ENABLED": "false",
})
open(path, "w", encoding="utf-8").write(json.dumps(document))
PY
STUB_ACTIVATION_MODE=present STUB_PASSWORD="$password" expect_status 0 \
  "a valid Reports cutover activation prepares the override" qa reports-service "$tmp/runtime"
if [[ "${HM36_RDS_REPORTS_SERVICE_DB_PASSWORD:-}" == "$password" ]]; then
  pass "the Reports activation uses its own service-specific password variable"
else
  fail "the Reports activation uses its own service-specific password variable"
fi

if grep -q 'rds_activation_prepare "\$environment" "\$service" "\$activation_dir"' \
    "$REPO_ROOT/scripts/deploy-services.sh" &&
  grep -q 'compose_args+=(--file "\$override")' "$REPO_ROOT/scripts/deploy-services.sh"; then
  pass "deploy-services applies activation overrides on every release"
else
  fail "deploy-services applies activation overrides on every release"
fi

if ((failures > 0)); then
  echo "$failures RDS activation assertion(s) failed."
  exit 1
fi

echo "All RDS activation assertions passed."
