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
    echo "123456789012"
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
  --public-url "https://matiasfernandezqa1.distribuidauce.org"

if grep -q 'HUELLAMAP_PUBLIC_URL=https://matiasfernandezqa1.distribuidauce.org' "$render_public/compose.yaml" 2>/dev/null; then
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

if ((failures > 0)); then
  echo "$failures deploy-services assertion(s) failed."
  exit 1
fi

echo "All deploy-services assertions passed."
