#!/usr/bin/env bash
# Failure-path and render-path tests for deploy-services.sh and
# verify-deployment.sh. These tests intentionally stop before any Docker or
# AWS side effect: successful paths use --render-only or stubbed binaries.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DEPLOY="$REPO_ROOT/scripts/deploy-services.sh"
VERIFY="$REPO_ROOT/scripts/verify-deployment.sh"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
project_dir="$tmp/project"

failures=0

pass() {
  echo "PASS: $1"
}

fail() {
  echo "FAIL: $1"
  failures=$((failures + 1))
}

expect_failure() {
  local description="$1"
  shift
  if "$@" >"$tmp/last-output.log" 2>&1; then
    fail "$description (unexpectedly succeeded)"
    cat "$tmp/last-output.log"
  else
    pass "$description"
  fi
}

expect_success() {
  local description="$1"
  shift
  if "$@" >"$tmp/last-output.log" 2>&1; then
    pass "$description"
  else
    fail "$description"
    cat "$tmp/last-output.log"
  fi
}

digest="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
digest2="fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210"
commit="0123456789abcdef0123456789abcdef01234567"
frontend_sha="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

write_manifest() {
  local path="$1"
  local environment="$2"
  local service_name="$3"
  cat >"$path" <<JSON
{
  "schema": 1,
  "environment": "$environment",
  "release_id": "qa-test-1",
  "source_commit": "$commit",
  "source_ref": "refs/heads/qa",
  "created_at": "2026-11-30T10:00:00Z",
  "validated": true,
  "validated_at": "2026-11-30T10:05:00Z",
  "quality_gates": {
    "unit": "passed",
    "functional": "passed",
    "load": "passed",
    "e2e": "passed",
    "source_commit": "$commit",
    "release_id": "qa-test-1",
    "workflow_run_id": "123456"
  },
  "services": [
    {
      "name": "$service_name",
      "repository": "huellamap/$service_name",
      "tag": "$commit",
      "digest": "sha256:$digest"
    }
  ]
}
JSON
}

write_multi_manifest() {
  local path="$1"
  local environment="$2"
  cat >"$path" <<JSON
{
  "schema": 1,
  "environment": "$environment",
  "release_id": "qa-test-multi",
  "source_commit": "$commit",
  "source_ref": "refs/heads/qa",
  "created_at": "2026-11-30T10:00:00Z",
  "validated": true,
  "validated_at": "2026-11-30T10:05:00Z",
  "quality_gates": {
    "unit": "passed",
    "functional": "passed",
    "load": "passed",
    "e2e": "passed",
    "source_commit": "$commit",
    "release_id": "qa-test-multi",
    "workflow_run_id": "123456"
  },
  "services": [
    {
      "name": "identity-service",
      "repository": "huellamap/identity-service",
      "tag": "$commit",
      "digest": "sha256:$digest"
    },
    {
      "name": "reports-service",
      "repository": "huellamap/reports-service",
      "tag": "$commit",
      "digest": "sha256:$digest2"
    }
  ]
}
JSON
}

write_frontend_manifest() {
  local path="$1"
  local environment="$2"
  cat >"$path" <<JSON
{
  "schema": 1,
  "environment": "$environment",
  "release_id": "qa-test-frontend",
  "source_commit": "$commit",
  "source_ref": "refs/heads/qa",
  "created_at": "2026-11-30T10:00:00Z",
  "validated": true,
  "validated_at": "2026-11-30T10:05:00Z",
  "quality_gates": {
    "unit": "passed",
    "functional": "passed",
    "load": "passed",
    "e2e": "passed",
    "source_commit": "$commit",
    "release_id": "qa-test-frontend",
    "workflow_run_id": "123456"
  },
  "services": [
    {
      "name": "identity-service",
      "repository": "huellamap/identity-service",
      "tag": "$commit",
      "digest": "sha256:$digest"
    }
  ],
  "frontend": {
    "bucket": "huellamap-frontend-qa-485209667102",
    "key": "releases/$commit/frontend.tgz",
    "sha256": "$frontend_sha"
  }
}
JSON
}

echo "not json" >"$tmp/invalid.json"
write_manifest "$tmp/valid-qa.json" qa "identity-service"
write_manifest "$tmp/valid-prod.json" prod "identity-service"
write_manifest "$tmp/ghost.json" qa "ghost-service"
write_multi_manifest "$tmp/multi-qa.json" qa
write_frontend_manifest "$tmp/frontend-qa.json" qa

mkdir -p "$tmp/frontend-src"
printf '%s\n' '<!doctype html><title>frontend-only test</title>' >"$tmp/frontend-src/index.html"
tar -czf "$tmp/frontend.tgz" -C "$tmp/frontend-src" index.html
frontend_archive_sha="$(sha256sum "$tmp/frontend.tgz" | cut -d ' ' -f 1)"
python3 - "$tmp/frontend-qa.json" "$tmp/frontend-only-qa.json" "$frontend_archive_sha" <<'PY'
import json
import sys

manifest = json.load(open(sys.argv[1], encoding="utf-8"))
manifest["frontend"]["sha256"] = sys.argv[3]
json.dump(manifest, open(sys.argv[2], "w", encoding="utf-8"))
PY

# --- Argument and manifest failure paths --------------------------------------
expect_failure "deploy rejects a missing manifest file" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/nope.json" --project-dir "$project_dir"

expect_failure "deploy rejects an invalid JSON manifest" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/invalid.json" --project-dir "$project_dir"

expect_failure "deploy rejects a missing --environment" \
  "$DEPLOY" --manifest-file "$tmp/valid-qa.json" --project-dir "$project_dir"

expect_failure "deploy rejects an unknown environment" \
  "$DEPLOY" --environment staging --manifest-file "$tmp/valid-qa.json" --project-dir "$project_dir"

expect_failure "deploy rejects manifest environment mismatch" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/valid-prod.json" --project-dir "$project_dir"

expect_failure "deploy rejects services outside the catalog before touching Docker" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/ghost.json" --project-dir "$project_dir"

expect_failure "deploy rejects combined --manifest-file and --manifest-b64" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/valid-qa.json" --manifest-b64 "AAAA" --project-dir "$project_dir"

expect_failure "deploy rejects invalid Base64 manifests" \
  "$DEPLOY" --environment qa --manifest-b64 "!!!not-base64!!!" --project-dir "$project_dir"

expect_failure "deploy rejects no manifest source" \
  "$DEPLOY" --environment qa --project-dir "$project_dir"

expect_failure "deploy rejects combined --from-active and --manifest-file" \
  "$DEPLOY" --environment qa --from-active --manifest-file "$tmp/valid-qa.json" --project-dir "$project_dir"

expect_failure "deploy rejects combined --from-active and --render-only" \
  "$DEPLOY" --environment qa --from-active --render-only --project-dir "$project_dir"

expect_failure "deploy rejects a non-positive --wait-timeout" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/valid-qa.json" --project-dir "$project_dir" --wait-timeout 0

expect_failure "deploy rejects a whitespace --public-url" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/valid-qa.json" --project-dir "$project_dir" --public-url "http://bad host/"

expect_failure "deploy rejects a non-http --public-url" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/valid-qa.json" --project-dir "$project_dir" --public-url "ftp://example.invalid/"

expect_failure "verify rejects a missing manifest file" \
  "$VERIFY" --environment qa --manifest-file "$tmp/nope.json" --project-dir "$project_dir"

expect_failure "verify rejects an invalid JSON manifest" \
  "$VERIFY" --environment qa --manifest-file "$tmp/invalid.json" --project-dir "$project_dir"

expect_failure "verify rejects manifest environment mismatch" \
  "$VERIFY" --environment prod --manifest-file "$tmp/valid-qa.json" --project-dir "$project_dir"

expect_failure "verify rejects services outside the catalog" \
  "$VERIFY" --environment qa --manifest-file "$tmp/ghost.json" --project-dir "$project_dir"

expect_failure "verify rejects a non-positive timeout" \
  "$VERIFY" --environment qa --manifest-file "$tmp/valid-qa.json" --project-dir "$project_dir" --timeout 0

# --- --from-active fails closed without AWS credentials -----------------------
stub_bin="$tmp/bin"
mkdir -p "$stub_bin"

cat >"$stub_bin/aws" <<'STUB'
#!/usr/bin/env bash
exit 1
STUB
chmod +x "$stub_bin/aws"

expect_failure "deploy --from-active fails closed when AWS credentials do not work" \
  env PATH="$stub_bin:$PATH" "$DEPLOY" --environment qa --from-active --project-dir "$project_dir"

cat >"$stub_bin/aws" <<'STUB'
#!/usr/bin/env bash
case "$*" in
  *"sts get-caller-identity"*)
    echo "485209667102"
    ;;
  *"releases/active"*)
    exit 1
    ;;
  *)
    exit 1
    ;;
esac
STUB
chmod +x "$stub_bin/aws"

expect_success "deploy --from-active is a no-op when no active release exists" \
  env PATH="$stub_bin:$PATH" "$DEPLOY" --environment qa --from-active --project-dir "$project_dir"

# --- --render-only: successful Compose generation -----------------------------
render_dir="$tmp/render"
expect_success "deploy --render-only generates a Compose file with a registry override" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/valid-qa.json" \
  --project-dir "$render_dir" --render-only --registry test.invalid

compose_file="$render_dir/compose.yaml"
if [[ -f "$compose_file" ]]; then
  pass "render-only writes compose.yaml"
else
  fail "render-only writes compose.yaml"
fi

if grep -q 'image: test.invalid/huellamap/identity-service@sha256:' "$compose_file" 2>/dev/null; then
  pass "rendered Compose pins the image by digest on the given registry"
else
  fail "rendered Compose pins the image by digest on the given registry"
fi

if grep -q '127.0.0.1:8081:8080' "$compose_file" 2>/dev/null; then
  pass "identity-service binds the loopback-only host port 8081"
else
  fail "identity-service binds the loopback-only host port 8081"
fi

if grep -qE '^    mem_limit: 1024m$' "$compose_file" 2>/dev/null; then
  pass "identity-service Compose limit is 1 GiB"
else
  fail "identity-service Compose limit is 1 GiB"
fi

if grep -qE '^\s*-\s*"?8080:"?' "$compose_file" 2>/dev/null; then
  fail "no service binds a bare (non-loopback) host port"
else
  pass "no service binds a bare (non-loopback) host port"
fi

if grep -q 'SPRING_PROFILES_ACTIVE=qa' "$compose_file" 2>/dev/null; then
  pass "rendered Compose carries the environment profile"
else
  fail "rendered Compose carries the environment profile"
fi

if grep -q 'env_file' "$compose_file" 2>/dev/null; then
  fail "render-only never references a secrets env file"
else
  pass "render-only never references a secrets env file"
fi

# The docker CLI is available on GitHub-hosted runners; local toolchains
# without a working CLI skip this check (CI runs the compose-validation job
# as well).
validate_compose() {
  local file="$1"
  local description="$2"
  if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
    echo "SKIP: $description (docker CLI unavailable locally; CI validates Compose)"
    return 0
  fi
  if docker compose -f "$file" config -q >/dev/null 2>&1; then
    pass "$description"
  else
    fail "$description"
  fi
}

validate_compose "$compose_file" "docker compose config validates the rendered file"

render_public="$tmp/render-public"
expect_success "deploy --render-only accepts an https public URL" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/valid-qa.json" \
  --project-dir "$render_public" --render-only --registry test.invalid \
  --public-url "https://qa.huellamap.dynv6.net"

if grep -q 'HUELLAMAP_PUBLIC_URL=https://qa.huellamap.dynv6.net' "$render_public/compose.yaml" 2>/dev/null; then
  pass "rendered Compose carries HUELLAMAP_PUBLIC_URL"
else
  fail "rendered Compose carries HUELLAMAP_PUBLIC_URL"
fi

render_no_public="$tmp/render-no-public"
expect_success "deploy --render-only works without a public URL" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/valid-qa.json" \
  --project-dir "$render_no_public" --render-only --registry test.invalid

if grep -q 'HUELLAMAP_PUBLIC_URL' "$render_no_public/compose.yaml" 2>/dev/null; then
  fail "rendered Compose omits HUELLAMAP_PUBLIC_URL when not provided"
else
  pass "rendered Compose omits HUELLAMAP_PUBLIC_URL when not provided"
fi

render_multi="$tmp/render-multi"
expect_success "deploy --render-only renders the Sprint 1 multi-service catalog" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/multi-qa.json" \
  --project-dir "$render_multi" --render-only --registry test.invalid

if grep -q '127.0.0.1:8081:8080' "$render_multi/compose.yaml" 2>/dev/null &&
  grep -q '127.0.0.1:8082:8080' "$render_multi/compose.yaml" 2>/dev/null; then
  pass "identity and reports bind loopback ports 8081 and 8082"
else
  fail "identity and reports bind loopback ports 8081 and 8082"
fi

validate_compose "$render_multi/compose.yaml" "docker compose config validates the multi-service file"

# --- Runtime SecureString retrieval (synthetic credentials only) --------------
secret_stub_bin="$tmp/secret-stubs"
mkdir -p "$secret_stub_bin"
identity_secret_file="$tmp/identity-secret.env"
reports_secret_file="$tmp/reports-secret.env"
identity_admin_password='synthetic!#%^&*()+,.:@_-1234567890'
reports_groq_key='synthetic_groq_key=abc-123'

identity_bundle=$'KC_BOOTSTRAP_ADMIN_USERNAME=synthetic-admin\n'
identity_bundle+=$'KC_BOOTSTRAP_ADMIN_PASSWORD='"$identity_admin_password"$'\n'
identity_bundle+=$'KC_DB=postgres\nKC_DB_URL=jdbc:postgresql://10.10.10.10:5432/keycloak\n'
identity_bundle+=$'KC_DB_USERNAME=keycloak\nKC_DB_PASSWORD=synthetic-keycloak-db-password\n'
identity_bundle+=$'KC_HOSTNAME=https://qa.huellamap.dynv6.net/auth\n'
identity_bundle+=$'KC_HOSTNAME_STRICT=true\nJAVA_OPTS_APPEND=-Xms256m -Xmx512m'
printf '%s' "$identity_bundle" >"$identity_secret_file"

reports_bundle=$'REPORTS_DB_URL=jdbc:postgresql://10.10.10.10:5432/reports\n'
reports_bundle+=$'REPORTS_DB_USER=reports\nREPORTS_DB_PASSWORD=synthetic-reports-db-password\n'
reports_bundle+=$'KAFKA_BOOTSTRAP_SERVERS=10.10.10.10:9092\nREPORTS_KAFKA_TOPIC=reports.events\n'
reports_bundle+=$'REPORTS_KAFKA_RETENTION_MS=604800000\nREPORTS_KAFKA_RETENTION_BYTES=1073741824\n'
reports_bundle+=$'REPORTS_S3_BUCKET=huellamap-reports-qa-485209667102\nAWS_REGION=us-east-1\n'
reports_bundle+=$'OIDC_ISSUER_URI=https://qa.huellamap.dynv6.net/auth/realms/huellamap\n'
reports_bundle+=$'OIDC_JWKS_URI=http://identity-service:8080/auth/realms/huellamap/protocol/openid-connect/certs\n'
reports_bundle+=$'OIDC_AUDIENCE=reports-service\nN8N_ENABLED=false\nGROQ_ENABLED=true\n'
reports_bundle+="GROQ_API_KEY=$reports_groq_key"$'\n'
reports_bundle+=$'GROQ_MODEL=qwen/qwen3.8-27b\nGROQ_MAX_REQUESTS_PER_HOUR=10'
printf '%s' "$reports_bundle" >"$reports_secret_file"

cat >"$secret_stub_bin/aws" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail

record_event() {
  if [[ -n "${DEPLOY_EVENT_LOG:-}" ]]; then
    printf '%s\n' "$1" >>"$DEPLOY_EVENT_LOG"
  fi
}

if [[ "${1:-}" == "s3" && "${2:-}" == "cp" ]]; then
  [[ -n "${FRONTEND_ARCHIVE_FILE:-}" ]]
  cat "$FRONTEND_ARCHIVE_FILE" >"${4:?}"
  exit 0
fi

if [[ "${1:-}" == "sts" && "${2:-}" == "get-caller-identity" ]]; then
  account="${AWS_STUB_ACCOUNT_ID:-485209667102}"
  region=""
  while (($#)); do
    if [[ "$1" == "--region" ]]; then
      region="${2:-}"
      shift 2
    else
      shift
    fi
  done
  record_event "sts|$account|$region"
  printf '%s\n' "$account"
  exit 0
fi

if [[ "${1:-}" == "ecr" && "${2:-}" == "get-login-password" ]]; then
  region=""
  while (($#)); do
    if [[ "$1" == "--region" ]]; then
      region="${2:-}"
      shift 2
    else
      shift
    fi
  done
  record_event "ecr-token|$region"
  if [[ "${AWS_STUB_ECR_FAIL:-0}" == "1" ]]; then
    exit 1
  fi
  printf '%s\n' "synthetic-ecr-password"
  exit 0
fi

parameter_name=""
with_decryption=false
while (($#)); do
  case "$1" in
    --name)
      parameter_name="${2:-}"
      shift 2
      ;;
    --with-decryption)
      with_decryption=true
      shift
      ;;
    *)
      shift
      ;;
  esac
done
if [[ -n "$parameter_name" && -n "${AWS_STUB_CALL_LOG:-}" ]]; then
  printf '%s|%s\n' "$parameter_name" "$with_decryption" >>"$AWS_STUB_CALL_LOG"
fi
case "$parameter_name" in
  /huellamap/qa/compute/activation/reports-service)
    printf '%s\n' "${AWS_STUB_REPORTS_COMPUTE_TARGET:-ec2}"
    ;;
  /huellamap/qa/compute/activation/identity-service)
    [[ "${AWS_STUB_COMPUTE_TARGET:-ec2}" != missing ]] || exit 1
    printf '%s\n' "${AWS_STUB_COMPUTE_TARGET:-ec2}"
    ;;
  /huellamap/qa/app/releases/active)
    printf '%s\n' "${AWS_STUB_ACTIVE_RELEASE_ID:-qa-test-multi}"
    ;;
  /huellamap/qa/app/releases/*)
    cat "$ACTIVE_RELEASE_FILE"
    ;;
  /huellamap/qa/app/secrets/identity-service)
    if [[ "${AWS_STUB_FORCE_CIPHERTEXT:-0}" == "1" || "$with_decryption" != true ]]; then
      printf '%s\n' "AQICAHsynthetic-ciphertext"
      exit 0
    fi
    cat "$IDENTITY_SECRET_FILE"
    ;;
  /huellamap/qa/app/secrets/reports-service)
    if [[ "${AWS_STUB_FORCE_CIPHERTEXT:-0}" == "1" || "$with_decryption" != true ]]; then
      printf '%s\n' "AQICAHsynthetic-ciphertext"
      exit 0
    fi
    cat "$REPORTS_SECRET_FILE"
    ;;
  /huellamap/qa/rds/activation/*)
    printf '%s\n' "An error occurred (ParameterNotFound) when calling the GetParameter operation" >&2
    exit 254
    ;;
  *)
    exit 2
    ;;
esac
STUB
cat >"$secret_stub_bin/systemctl" <<'STUB'
#!/usr/bin/env bash
exit 0
STUB
cat >"$secret_stub_bin/docker" <<'STUB'
#!/usr/bin/env bash
record_event() {
  if [[ -n "${DEPLOY_EVENT_LOG:-}" ]]; then
    printf '%s\n' "$1" >>"$DEPLOY_EVENT_LOG"
  fi
}

if [[ "$1" == "inspect" ]]; then
  printf '%s\n' "running"
  exit 0
fi
if [[ "$1" == "login" ]]; then
  registry="${@: -1}"
  record_event "docker-login|$(id -u)|$DOCKER_CONFIG|$registry"
  if [[ "$*" != *"--username AWS --password-stdin"* ||
    "$registry" != "${EXPECTED_ECR_REGISTRY:-}" ]]; then
    exit 1
  fi
  IFS= read -r password || true
  if [[ "$password" != "synthetic-ecr-password" ]]; then
    exit 1
  fi
  if [[ "${DOCKER_STUB_LOGIN_FAIL:-0}" == "1" ]]; then
    exit 1
  fi
  mkdir -p "$DOCKER_CONFIG"
  printf '%s\n' '{"auths":{}}' >"$DOCKER_CONFIG/config.json"
  exit 0
fi
if [[ "$1" == "compose" ]]; then
  shift
  case " $* " in
    *" version "*) exit 0 ;;
    *" pull "*)
      record_event "compose-pull|$(id -u)|$DOCKER_CONFIG"
      [[ -f "$DOCKER_CONFIG/config.json" ]]
      exit $?
      ;;
    *" up "*)
      record_event "compose-up|$(id -u)|$DOCKER_CONFIG"
      [[ " $* " == *" --pull never "* ]]
      exit $?
      ;;
    *" ps -q "*) printf '%s\n' "synthetic-container-id"; exit 0 ;;
  esac
fi
exit 1
STUB
cat >"$secret_stub_bin/curl" <<'STUB'
#!/usr/bin/env bash
printf '%s' "200"
STUB
chmod +x "$secret_stub_bin/aws" "$secret_stub_bin/systemctl" \
  "$secret_stub_bin/docker" "$secret_stub_bin/curl"

ciphertext_project="$tmp/runtime-ciphertext"
expect_failure "deployment rejects synthetic encrypted SecureString ciphertext" \
  env AWS_STUB_FORCE_CIPHERTEXT=1 \
  PATH="$secret_stub_bin:$PATH" \
  HUELLAMAP_WWW_DIR="$tmp/runtime-ciphertext-www" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/multi-qa.json" \
  --project-dir "$ciphertext_project" --wait-timeout 1
if grep -Fq "contains a malformed line" "$tmp/last-output.log"; then
  pass "synthetic ciphertext reproduces the SecureString parser failure"
else
  fail "synthetic ciphertext reproduces the SecureString parser failure"
  cat "$tmp/last-output.log"
fi

assert_ecr_event_order() {
  local event_log="$1"
  local expected_config="$2"
  local expected_registry="$3"
  local token_line login_line pull_line up_line login_event pull_event
  token_line="$(grep -n '^ecr-token|us-east-1$' "$event_log" | head -n1 | cut -d: -f1 || true)"
  login_line="$(grep -n '^docker-login|' "$event_log" | head -n1 | cut -d: -f1 || true)"
  pull_line="$(grep -n '^compose-pull|' "$event_log" | head -n1 | cut -d: -f1 || true)"
  up_line="$(grep -n '^compose-up|' "$event_log" | head -n1 | cut -d: -f1 || true)"
  login_event="$(grep '^docker-login|' "$event_log" | head -n1 || true)"
  pull_event="$(grep '^compose-pull|' "$event_log" | head -n1 || true)"

  if [[ -z "$token_line" || -z "$login_line" || -z "$pull_line" || -z "$up_line" ]] ||
    ((token_line >= login_line || login_line >= pull_line || pull_line >= up_line)); then
    fail "ECR token, Docker login, Compose pull, and Compose up run in order"
    return
  fi

  local event uid config registry
  IFS='|' read -r event uid config registry <<<"$login_event"
  if [[ "$uid" != "$(id -u)" || "$config" != "$expected_config" ||
    "$registry" != "$expected_registry" ]]; then
    fail "Docker ECR login uses the expected registry, user, and private config"
    return
  fi
  IFS='|' read -r event uid config <<<"$pull_event"
  if [[ "$uid" != "$(id -u)" || "$config" != "$expected_config" ]]; then
    fail "Docker Compose pull uses the same user and config as ECR login"
    return
  fi

  pass "ECR token, Docker login, Compose pull, and Compose up run in order"
  pass "Docker login and Compose pull share the expected user and config"
}

runtime_project="$tmp/runtime-secrets"
runtime_aws_log="$tmp/runtime-aws-calls.log"
runtime_events="$tmp/runtime-events.log"
runtime_docker_config="$tmp/docker-config-runtime"
runtime_registry="485209667102.dkr.ecr.us-east-1.amazonaws.com"
expect_success "deployment decrypts both synthetic Identity and Reports SecureStrings" \
  env AWS_STUB_CALL_LOG="$runtime_aws_log" \
  DEPLOY_EVENT_LOG="$runtime_events" \
  AWS_REGION=us-east-1 \
  AWS_STUB_ACCOUNT_ID=485209667102 \
  DOCKER_CONFIG="$runtime_docker_config" \
  EXPECTED_DOCKER_CONFIG="$runtime_docker_config" \
  EXPECTED_ECR_REGISTRY="$runtime_registry" \
  IDENTITY_SECRET_FILE="$identity_secret_file" \
  REPORTS_SECRET_FILE="$reports_secret_file" \
  PATH="$secret_stub_bin:$PATH" \
  HUELLAMAP_WWW_DIR="$tmp/runtime-secrets-www" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/multi-qa.json" \
  --project-dir "$runtime_project" --wait-timeout 1

assert_ecr_event_order "$runtime_events" "$runtime_docker_config" "$runtime_registry"
if [[ "$(stat -c '%a' "$runtime_docker_config/config.json")" == "600" ]]; then
  pass "Docker ECR credentials are stored with owner-only permissions"
else
  fail "Docker ECR credentials are stored with owner-only permissions"
fi

for parameter in identity-service reports-service; do
  if grep -F "/huellamap/qa/app/secrets/$parameter|true" "$runtime_aws_log" >/dev/null; then
    pass "runtime requests $parameter SecureString with decryption"
  else
    fail "runtime requests $parameter SecureString with decryption"
  fi
done

if grep -Fqx "KC_BOOTSTRAP_ADMIN_PASSWORD=$identity_admin_password" "$runtime_project/.app-secrets.env" &&
  grep -Fqx "GROQ_API_KEY=$reports_groq_key" "$runtime_project/.app-secrets.env"; then
  pass "runtime preserves synthetic special characters and equals in secret values"
else
  fail "runtime preserves synthetic special characters and equals in secret values"
fi

if grep -Fq "$identity_admin_password" "$tmp/last-output.log" ||
  grep -Fq "$reports_groq_key" "$tmp/last-output.log"; then
  fail "runtime does not log secret values"
else
  pass "runtime does not log secret values"
fi

if LC_ALL=C grep -q $'\r' "$runtime_project/.app-secrets.env"; then
  fail "runtime env file uses LF line endings"
else
  pass "runtime env file uses LF line endings"
fi
runtime_env_last_byte="$(tail -c 1 "$runtime_project/.app-secrets.env" | od -An -tu1 | tr -d '[:space:]')"
if [[ "$runtime_env_last_byte" == "10" ]]; then
  pass "runtime env file ends with a newline"
else
  fail "runtime env file ends with a newline"
fi

validate_compose "$runtime_project/compose.yaml" \
  "docker compose config accepts the synthetic Identity and Reports env file"

if grep -Fq "$runtime_registry/huellamap/identity-service@sha256:$digest" \
  "$runtime_project/compose.yaml" &&
  grep -Fq "$runtime_registry/huellamap/reports-service@sha256:$digest2" \
    "$runtime_project/compose.yaml"; then
  pass "runtime Compose images use the validated account registry and immutable digests"
else
  fail "runtime Compose images use the validated account registry and immutable digests"
fi

expect_failure "deployment rejects a QA AWS account mismatch before ECR access" \
  env AWS_REGION=us-east-1 AWS_STUB_ACCOUNT_ID=911352156609 \
  PATH="$secret_stub_bin:$PATH" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/multi-qa.json" \
  --project-dir "$tmp/runtime-wrong-account" --wait-timeout 1
if grep -Fq "AWS account mismatch for qa ECR access" "$tmp/last-output.log"; then
  pass "AWS account mismatch is reported explicitly"
else
  fail "AWS account mismatch is reported explicitly"
fi

wrong_account_ssm_log="$tmp/wrong-account-ssm.log"
expect_failure "active-release deployment validates its AWS account before reading SSM" \
  env AWS_STUB_CALL_LOG="$wrong_account_ssm_log" \
  AWS_REGION=us-east-1 AWS_STUB_ACCOUNT_ID=911352156609 \
  PATH="$secret_stub_bin:$PATH" \
  "$DEPLOY" --environment qa --from-active \
  --project-dir "$tmp/runtime-wrong-active-account" --wait-timeout 1
if grep -Fq "AWS account mismatch for qa ECR access" "$tmp/last-output.log" &&
  [[ ! -s "$wrong_account_ssm_log" ]]; then
  pass "active-release account mismatch fails before SSM Parameter Store access"
else
  fail "active-release account mismatch fails before SSM Parameter Store access"
fi

expect_failure "deployment rejects a region mismatch before AWS access" \
  env AWS_REGION=us-west-2 PATH="$secret_stub_bin:$PATH" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/multi-qa.json" \
  --project-dir "$tmp/runtime-wrong-region" --wait-timeout 1
if grep -Fq "does not match the validated qa region" "$tmp/last-output.log"; then
  pass "AWS region mismatch is reported explicitly"
else
  fail "AWS region mismatch is reported explicitly"
fi

failed_ecr_events="$tmp/failed-ecr-events.log"
expect_failure "deployment fails closed when synthetic ECR authentication fails" \
  env DEPLOY_EVENT_LOG="$failed_ecr_events" \
  AWS_REGION=us-east-1 AWS_STUB_ACCOUNT_ID=485209667102 AWS_STUB_ECR_FAIL=1 \
  DOCKER_CONFIG="$tmp/docker-config-failed-ecr" \
  EXPECTED_ECR_REGISTRY="$runtime_registry" \
  IDENTITY_SECRET_FILE="$identity_secret_file" \
  REPORTS_SECRET_FILE="$reports_secret_file" \
  PATH="$secret_stub_bin:$PATH" \
  HUELLAMAP_WWW_DIR="$tmp/runtime-failed-ecr-www" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/multi-qa.json" \
  --project-dir "$tmp/runtime-failed-ecr" --wait-timeout 1
if grep -Fq "ECR authentication failed for $runtime_registry in us-east-1" "$tmp/last-output.log" &&
  ! grep -q '^compose-pull|' "$failed_ecr_events"; then
  pass "ECR authentication errors are explicit and stop before Compose pull"
else
  fail "ECR authentication errors are explicit and stop before Compose pull"
  cat "$tmp/last-output.log"
  cat "$failed_ecr_events" 2>/dev/null || true
fi
if grep -Fq "synthetic-ecr-password" "$tmp/last-output.log"; then
  fail "ECR credentials are not logged on authentication failure"
else
  pass "ECR credentials are not logged on authentication failure"
fi

docker_login_failure_events="$tmp/docker-login-failure-events.log"
expect_failure "deployment fails closed when Docker rejects the synthetic ECR token" \
  env DEPLOY_EVENT_LOG="$docker_login_failure_events" \
  AWS_REGION=us-east-1 AWS_STUB_ACCOUNT_ID=485209667102 \
  DOCKER_STUB_LOGIN_FAIL=1 \
  DOCKER_CONFIG="$tmp/docker-config-login-failure" \
  EXPECTED_ECR_REGISTRY="$runtime_registry" \
  IDENTITY_SECRET_FILE="$identity_secret_file" \
  REPORTS_SECRET_FILE="$reports_secret_file" \
  PATH="$secret_stub_bin:$PATH" \
  HUELLAMAP_WWW_DIR="$tmp/runtime-login-failure-www" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/multi-qa.json" \
  --project-dir "$tmp/runtime-login-failure" --wait-timeout 1
if grep -Fq "ECR authentication failed for $runtime_registry in us-east-1" "$tmp/last-output.log" &&
  ! grep -q '^compose-pull|' "$docker_login_failure_events"; then
  pass "Docker login rejection stops before Compose pull with a useful error"
else
  fail "Docker login rejection stops before Compose pull with a useful error"
fi
if grep -Fq "synthetic-ecr-password" "$tmp/last-output.log"; then
  fail "Docker login rejection does not disclose the ECR token"
else
  pass "Docker login rejection does not disclose the ECR token"
fi

active_events="$tmp/active-events.log"
active_docker_config="$tmp/docker-config-active"
expect_success "active-release deployment authenticates to ECR before pull" \
  env ACTIVE_RELEASE_FILE="$tmp/multi-qa.json" \
  AWS_STUB_ACTIVE_RELEASE_ID=qa-test-multi \
  DEPLOY_EVENT_LOG="$active_events" \
  AWS_REGION=us-east-1 AWS_STUB_ACCOUNT_ID=485209667102 \
  DOCKER_CONFIG="$active_docker_config" \
  EXPECTED_DOCKER_CONFIG="$active_docker_config" \
  EXPECTED_ECR_REGISTRY="$runtime_registry" \
  IDENTITY_SECRET_FILE="$identity_secret_file" \
  REPORTS_SECRET_FILE="$reports_secret_file" \
  PATH="$secret_stub_bin:$PATH" \
  HUELLAMAP_WWW_DIR="$tmp/runtime-active-www" \
  "$DEPLOY" --environment qa --from-active \
  --project-dir "$tmp/runtime-active" --wait-timeout 1
assert_ecr_event_order "$active_events" "$active_docker_config" "$runtime_registry"

if grep -Fq 'payload_deploy="$(gzip -c scripts/deploy-services.sh | base64 -w0)"' \
  "$REPO_ROOT/.github/workflows/reusable-deploy.yml" &&
  grep -Fq "printf '%s' '\$payload_deploy' | base64 -d | gzip -d > /opt/huellamap/app/deploy-services.sh" \
    "$REPO_ROOT/.github/workflows/reusable-deploy.yml" &&
  grep -Fq 'uses: ./.github/workflows/reusable-deploy.yml' \
    "$REPO_ROOT/.github/workflows/rollback.yml"; then
  pass "normal deployment and manual rollback deliver the current script over SSM"
else
  fail "normal deployment and manual rollback deliver the current script over SSM"
fi

if grep -Fq 'payload_deploy="$(gzip -c scripts/deploy-services.sh | base64 -w0)"' \
  "$REPO_ROOT/.github/workflows/deploy-qa.yml" &&
  grep -Fq 'payload_baseline="$(base64 -w0 "$baseline")"' \
    "$REPO_ROOT/.github/workflows/deploy-qa.yml" &&
  grep -Fq "/opt/huellamap/app/deploy-services.sh --environment qa --manifest-b64 '\$payload_baseline'" \
    "$REPO_ROOT/.github/workflows/deploy-qa.yml"; then
  pass "QA gate rollback delivers the current script and recorded baseline over SSM"
else
  fail "QA gate rollback delivers the current script and recorded baseline over SSM"
fi

if grep -Fq '= base64gzip(file("${path.module}/../../../../scripts/deploy-services.sh"))' \
  "$REPO_ROOT/infrastructure/terraform/modules/compute/main.tf" &&
  grep -Fq '/opt/huellamap/app/deploy-services.sh --environment ${environment} --from-active' \
    "$REPO_ROOT/infrastructure/terraform/modules/compute/templates/user-data.sh.tftpl"; then
  pass "ASG boot embeds the current script in the Launch Template"
else
  fail "ASG boot embeds the current script in the Launch Template"
fi

b64_manifest="$(base64 -w0 "$tmp/valid-qa.json" 2>/dev/null || base64 "$tmp/valid-qa.json" | tr -d '\n')"
render_b64="$tmp/render-b64"
expect_success "deploy --render-only accepts a Base64 manifest" \
  "$DEPLOY" --environment qa --manifest-b64 "$b64_manifest" \
  --project-dir "$render_b64" --render-only --registry test.invalid

gzip_b64_manifest="$(gzip -c "$tmp/valid-qa.json" | base64 -w0)"
expect_failure "deploy rejects a gzip-compressed Base64 manifest" \
  "$DEPLOY" --environment qa --manifest-b64 "$gzip_b64_manifest" \
  --project-dir "$tmp/render-gzip" --render-only --registry test.invalid
if grep -q 'UnicodeDecodeError' "$tmp/last-output.log"; then
  pass "gzip-compressed manifest reproduces the UTF-8 decode failure"
else
  fail "gzip-compressed manifest reproduces the UTF-8 decode failure"
  cat "$tmp/last-output.log"
fi

workflow_manifest_payloads="$(grep -Fc 'payload_manifest="$(base64 -w0 dist/release.json)"' \
  "$REPO_ROOT/.github/workflows/reusable-deploy.yml" || true)"
if [[ "$workflow_manifest_payloads" -eq 2 ]]; then
  pass "deploy and verification workflows send plain Base64 manifests over SSM"
else
  fail "deploy and verification workflows send plain Base64 manifests over SSM"
fi

expect_failure "deploy --render-only rejects services outside the catalog" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/ghost.json" \
  --project-dir "$tmp/render-ghost" --render-only --registry test.invalid

expect_failure "deploy --render-only rejects a missing manifest" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/nope.json" \
  --project-dir "$tmp/render-missing" --render-only --registry test.invalid

# --- frontend-only recovery does not require ECR or Docker --------------------
frontend_only_bin="$tmp/frontend-only-bin"
mkdir -p "$frontend_only_bin"
cat >"$frontend_only_bin/docker" <<'STUB'
#!/usr/bin/env bash
printf 'docker\n' >>"${FRONTEND_TOOL_LOG:?}"
exit 1
STUB
cat >"$frontend_only_bin/systemctl" <<'STUB'
#!/usr/bin/env bash
printf 'systemctl\n' >>"${FRONTEND_TOOL_LOG:?}"
exit 1
STUB
chmod +x "$frontend_only_bin/docker" "$frontend_only_bin/systemctl"

frontend_only_events="$tmp/frontend-only-events.log"
frontend_only_tools="$tmp/frontend-only-tools.log"
frontend_only_project="$tmp/frontend-only"
frontend_only_www="$tmp/frontend-only-www"
: >"$frontend_only_events"
: >"$frontend_only_tools"
expect_success "frontend-only deployment skips ECR and Docker" \
  env FRONTEND_ARCHIVE_FILE="$tmp/frontend.tgz" \
  DEPLOY_EVENT_LOG="$frontend_only_events" \
  FRONTEND_TOOL_LOG="$frontend_only_tools" \
  PATH="$frontend_only_bin:$secret_stub_bin:$PATH" \
  HUELLAMAP_WWW_DIR="$frontend_only_www" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/frontend-only-qa.json" \
  --project-dir "$frontend_only_project" --frontend-only --wait-timeout 1
if [[ "$(cat "$frontend_only_www/.release" 2>/dev/null)" == "$frontend_archive_sha" ]] &&
  [[ ! -e "$frontend_only_project/.app-secrets.env" ]] &&
  [[ ! -s "$frontend_only_tools" ]] &&
  ! grep -q '^ecr-token|' "$frontend_only_events"; then
  pass "frontend-only deployment swaps the frontend without ECR or Docker"
else
  fail "frontend-only deployment swaps the frontend without ECR or Docker"
fi

frontend_only_active_project="$tmp/frontend-only-active"
frontend_only_active_events="$tmp/frontend-only-active-events.log"
: >"$frontend_only_tools"
: >"$frontend_only_active_events"
expect_success "frontend-only --from-active skips ECR and Docker" \
  env FRONTEND_ARCHIVE_FILE="$tmp/frontend.tgz" \
  ACTIVE_RELEASE_FILE="$tmp/frontend-only-qa.json" \
  AWS_STUB_ACTIVE_RELEASE_ID=qa-test-frontend \
  DEPLOY_EVENT_LOG="$frontend_only_active_events" \
  FRONTEND_TOOL_LOG="$frontend_only_tools" \
  PATH="$frontend_only_bin:$secret_stub_bin:$PATH" \
  HUELLAMAP_WWW_DIR="$tmp/frontend-only-active-www" \
  "$DEPLOY" --environment qa --from-active \
  --project-dir "$frontend_only_active_project" --frontend-only --wait-timeout 1
if [[ "$(cat "$tmp/frontend-only-active-www/.release" 2>/dev/null)" == "$frontend_archive_sha" ]] &&
  [[ ! -s "$frontend_only_tools" ]] &&
  ! grep -q '^ecr-token|' "$frontend_only_active_events"; then
  pass "frontend-only --from-active swaps the frontend without ECR or Docker"
else
  fail "frontend-only --from-active swaps the frontend without ECR or Docker"
fi

# --- verify-deployment: frontend release marker (fail fast) -------------------
www_missing="$tmp/www-missing"
expect_failure "verify fails fast when the frontend marker file is missing" \
  env HUELLAMAP_WWW_DIR="$www_missing" \
  "$VERIFY" --environment qa --manifest-file "$tmp/frontend-qa.json" \
  --project-dir "$project_dir" --timeout 30

if grep -q "frontend marker" "$tmp/last-output.log" 2>/dev/null; then
  pass "missing-marker failure names the frontend marker"
else
  fail "missing-marker failure names the frontend marker"
fi

www_mismatch="$tmp/www-mismatch"
mkdir -p "$www_mismatch"
printf '%s' "$digest" >"$www_mismatch/.release"
expect_failure "verify fails on a frontend marker checksum mismatch" \
  env HUELLAMAP_WWW_DIR="$www_mismatch" \
  "$VERIFY" --environment qa --manifest-file "$tmp/frontend-qa.json" \
  --project-dir "$project_dir" --timeout 30

if grep -q "marker mismatch" "$tmp/last-output.log" 2>/dev/null; then
  pass "mismatch failure reports a marker mismatch"
else
  fail "mismatch failure reports a marker mismatch"
fi

www_ok="$tmp/www-ok"
mkdir -p "$www_ok"
printf '%s' "$frontend_sha" >"$www_ok/.release"
expect_failure "verify passes the frontend marker then fails on the unreachable entry point" \
  env HUELLAMAP_WWW_DIR="$www_ok" \
  "$VERIFY" --environment qa --manifest-file "$tmp/frontend-qa.json" \
  --project-dir "$project_dir" --timeout 1

if grep -q "VERIFY PASS frontend marker" "$tmp/last-output.log" 2>/dev/null; then
  pass "matching frontend marker passes before the entry check"
else
  fail "matching frontend marker passes before the entry check"
fi

for invalid_target in missing unknown; do
  expect_failure "QA compute marker $invalid_target fails closed" \
    env AWS_STUB_COMPUTE_TARGET="$invalid_target" PATH="$secret_stub_bin:$PATH" \
    "$DEPLOY" --environment qa --manifest-file "$tmp/multi-qa.json" \
    --project-dir "$tmp/compute-$invalid_target" --wait-timeout 1
  if [[ -e "$tmp/compute-$invalid_target/compose.yaml" ]]; then
    fail "QA compute marker $invalid_target blocked before Compose generation"
  fi
done

compute_project="$tmp/compute-switch"
expect_success "ECS activation delegates Identity and retains Reports" \
  env EXPECTED_ECR_REGISTRY="$runtime_registry" HUELLAMAP_WWW_DIR="$tmp/compute-www" AWS_STUB_COMPUTE_TARGET=ecs PATH="$secret_stub_bin:$PATH" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/multi-qa.json" \
  --project-dir "$compute_project" --wait-timeout 1
if ! grep -q '^  identity-service:' "$compute_project/compose.yaml" &&
    grep -q '^  reports-service:' "$compute_project/compose.yaml"; then
  pass "ECS activation excludes only Identity from Compose"
else
  fail "ECS activation excludes only Identity from Compose"
fi

expect_success "EC2 rollback re-enables the pinned Identity image" \
  env EXPECTED_ECR_REGISTRY="$runtime_registry" HUELLAMAP_WWW_DIR="$tmp/compute-www" AWS_STUB_COMPUTE_TARGET=ec2 PATH="$secret_stub_bin:$PATH" \
  "$DEPLOY" --environment qa --manifest-file "$tmp/multi-qa.json" \
  --project-dir "$compute_project" --wait-timeout 1
if grep -q '^  identity-service:' "$compute_project/compose.yaml"; then
  pass "EC2 rollback restores Identity to Compose"
else
  fail "EC2 rollback restores Identity to Compose"
fi

if ((failures > 0)); then
  echo "$failures deploy-services assertion(s) failed."
  exit 1
fi

echo "All deploy-services assertions passed."
