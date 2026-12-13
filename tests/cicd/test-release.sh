#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../../scripts/lib/release.sh
source "$SCRIPT_DIR/../../scripts/lib/release.sh"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

failures=0

pass() {
  echo "PASS: $1"
}

fail() {
  echo "FAIL: $1"
  failures=$((failures + 1))
}

digest="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
digest2="fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210"
commit="0123456789abcdef0123456789abcdef01234567"
commit2="89abcdef0123456789abcdef0123456789abcdef"

make_manifest() {
  local path="$1"
  local environment="$2"
  local validated="$3"
  local created_at="$4"
  local release_id="$5"
  local service_name="${6:-identity-service}"
  local source_commit="${7:-$commit}"
  local image_digest="${8:-$digest}"
  cat >"$path" <<JSON
{
  "schema": 1,
  "environment": "$environment",
  "release_id": "$release_id",
  "source_commit": "$source_commit",
  "source_ref": "refs/heads/qa",
  "created_at": "$created_at",
  "validated": $validated,
  "validated_at": null,
  "services": [
    {
      "name": "$service_name",
      "repository": "huellamap/$service_name",
      "tag": "$source_commit",
      "digest": "sha256:$image_digest"
    }
  ]
}
JSON
  if [[ "$validated" == "true" ]]; then
    python3 - "$path" "$source_commit" "$release_id" <<'PY'
import json
import sys

path, source_commit, release_id = sys.argv[1:]
manifest = json.load(open(path, encoding="utf-8"))
manifest["validated_at"] = manifest["created_at"]
manifest["quality_gates"] = {
    "unit": "passed",
    "functional": "passed",
    "load": "passed",
    "e2e": "passed",
    "source_commit": source_commit,
    "release_id": release_id,
    "workflow_run_id": "123456",
}
json.dump(manifest, open(path, "w", encoding="utf-8"))
PY
  fi
}

# --- manifest_validate --------------------------------------------------------
make_manifest "$tmp/ok.json" qa true "2026-11-30T10:00:00Z" "qa-ok-1"
if manifest_validate "$tmp/ok.json" qa >/dev/null 2>&1; then
  pass "valid manifest validates"
else
  fail "valid manifest validates"
fi

if manifest_validate "$tmp/ok.json" prod >/dev/null 2>&1; then
  fail "environment mismatch must fail validation"
else
  pass "environment mismatch fails validation"
fi

if manifest_validate "$tmp/missing.json" qa >/dev/null 2>&1; then
  fail "missing manifest file must fail validation"
else
  pass "missing manifest file fails validation"
fi

sed 's/sha256:[0-9a-f]*/sha256:deadbeef/' "$tmp/ok.json" >"$tmp/bad-digest.json"
if manifest_validate "$tmp/bad-digest.json" qa >/dev/null 2>&1; then
  fail "malformed digest must fail validation"
else
  pass "malformed digest fails validation"
fi

sed "s/$commit/0123456/" "$tmp/ok.json" >"$tmp/short-commit.json"
if manifest_validate "$tmp/short-commit.json" qa >/dev/null 2>&1; then
  fail "short source_commit must fail validation"
else
  pass "short source_commit fails validation"
fi

sed 's/"schema": 1,/"schema": 1,\n  "password": "hunter2",/' "$tmp/ok.json" >"$tmp/secret.json"
if manifest_validate "$tmp/secret.json" qa >/dev/null 2>&1; then
  fail "secret-like key must fail validation"
else
  pass "secret-like key fails validation"
fi

sed 's/"qa-ok-1"/"bad release id!"/' "$tmp/ok.json" >"$tmp/bad-id.json"
if manifest_validate "$tmp/bad-id.json" qa >/dev/null 2>&1; then
  fail "invalid release_id must fail validation"
else
  pass "invalid release_id fails validation"
fi

# --- manifest_validate: optional frontend binding -----------------------------
# Fixture mutations use python3 (jq is unavailable in the local WSL toolchain).
mutate_manifest() {
  local src="$1" dst="$2" expr="$3"
  python3 - "$src" "$dst" "$expr" <<'PY'
import json
import sys

src, dst, expr = sys.argv[1:4]
manifest = json.load(open(src, encoding="utf-8"))
if expr == "add-frontend":
    manifest["frontend"] = {
        "bucket": "huellamap-frontend-qa-485209667102",
        "key": "releases/0123456789abcdef0123456789abcdef01234567/frontend.tgz",
        "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    }
elif expr == "bad-sha":
    manifest["frontend"]["sha256"] = "not-a-sha"
elif expr == "bad-bucket":
    manifest["frontend"]["bucket"] = "Bad_Bucket"
elif expr == "not-object":
    manifest["frontend"] = "not-an-object"
elif expr == "remove-quality-gates":
    manifest.pop("quality_gates", None)
elif expr == "failed-unit":
    manifest["quality_gates"]["unit"] = "failed"
elif expr == "wrong-gate-commit":
    manifest["quality_gates"]["source_commit"] = "f" * 40
elif expr == "wrong-gate-release":
    manifest["quality_gates"]["release_id"] = "another-release"
elif expr == "bad-run-id":
    manifest["quality_gates"]["workflow_run_id"] = "not-a-run-id"
else:
    raise SystemExit(f"unknown mutation: {expr}")
json.dump(manifest, open(dst, "w", encoding="utf-8"))
PY
}

mutate_manifest "$tmp/ok.json" "$tmp/gates-missing.json" "remove-quality-gates"
mutate_manifest "$tmp/ok.json" "$tmp/gates-failed-unit.json" "failed-unit"
mutate_manifest "$tmp/ok.json" "$tmp/gates-wrong-commit.json" "wrong-gate-commit"
mutate_manifest "$tmp/ok.json" "$tmp/gates-wrong-release.json" "wrong-gate-release"
mutate_manifest "$tmp/ok.json" "$tmp/gates-bad-run-id.json" "bad-run-id"
for invalid_gates in "$tmp"/gates-*.json; do
  if manifest_validate "$invalid_gates" qa >/dev/null 2>&1; then
    fail "invalid or incomplete quality evidence must fail validation ($invalid_gates)"
  else
    pass "invalid or incomplete quality evidence fails validation ($(basename "$invalid_gates"))"
  fi
done

mutate_manifest "$tmp/ok.json" "$tmp/frontend-ok.json" "add-frontend"
mutate_manifest "$tmp/frontend-ok.json" "$tmp/frontend-bad-sha.json" "bad-sha"
mutate_manifest "$tmp/frontend-ok.json" "$tmp/frontend-bad-bucket.json" "bad-bucket"
mutate_manifest "$tmp/frontend-ok.json" "$tmp/frontend-not-object.json" "not-object"

if manifest_validate "$tmp/frontend-ok.json" qa >/dev/null 2>&1; then
  pass "manifest with valid frontend binding validates"
else
  fail "manifest with valid frontend binding validates"
fi

if manifest_validate "$tmp/frontend-bad-sha.json" qa >/dev/null 2>&1; then
  fail "frontend with malformed sha256 must fail validation"
else
  pass "frontend with malformed sha256 fails validation"
fi

if manifest_validate "$tmp/frontend-bad-bucket.json" qa >/dev/null 2>&1; then
  fail "frontend with invalid bucket must fail validation"
else
  pass "frontend with invalid bucket fails validation"
fi

if manifest_validate "$tmp/frontend-not-object.json" qa >/dev/null 2>&1; then
  fail "frontend non-object must fail validation"
else
  pass "frontend non-object fails validation"
fi

# --- release_select_exact -----------------------------------------------------
make_manifest "$tmp/exact-old.json" qa true "2026-11-30T09:00:00Z" "qa-exact-old"
make_manifest "$tmp/exact-new.json" qa true "2026-11-30T10:00:00Z" "qa-exact-new"
make_manifest "$tmp/other-commit.json" qa true "2026-11-30T11:00:00Z" "qa-other" identity-service "$commit2"

if release_select_exact "$commit" qa "$tmp/exact-old.json" "$tmp/exact-new.json" >/dev/null 2>&1; then
  if [[ "$RELEASE_SELECTED_ID" == "qa-exact-new" ]]; then
    pass "exact selection picks the newest created_at for the exact commit"
  else
    fail "exact selection picks the newest created_at for the exact commit (got $RELEASE_SELECTED_ID)"
  fi
else
  fail "exact selection picks the newest created_at for the exact commit"
fi

if release_select_exact "$commit2" qa "$tmp/exact-old.json" "$tmp/exact-new.json" >/dev/null 2>&1; then
  fail "selection for an unreleased commit must fail closed"
else
  pass "selection for an unreleased commit fails closed"
fi

if release_select_exact "$commit" qa "$tmp/other-commit.json" >/dev/null 2>&1; then
  fail "only a different-commit candidate must fail closed"
else
  pass "only a different-commit candidate fails closed"
fi

make_manifest "$tmp/unvalidated.json" qa false "2026-11-30T11:00:00Z" "qa-unvalidated"
if release_select_exact "$commit" qa "$tmp/exact-new.json" "$tmp/unvalidated.json" >/dev/null 2>&1; then
  fail "unvalidated newest exact match must fail closed"
else
  pass "unvalidated newest exact match fails closed"
fi

if release_select_exact "$commit" qa "$tmp/does-not-exist.json" >/dev/null 2>&1; then
  fail "missing candidate must fail closed"
else
  pass "missing candidate fails closed"
fi

echo "garbage" >"$tmp/garbage.json"
if release_select_exact "$commit" qa "$tmp/garbage.json" >/dev/null 2>&1; then
  fail "unparseable candidate must fail closed"
else
  pass "unparseable candidate fails closed"
fi

make_manifest "$tmp/prod-like.json" prod true "2026-11-30T12:00:00Z" "prod-new"
if release_select_exact "$commit" qa "$tmp/exact-new.json" "$tmp/prod-like.json" >/dev/null 2>&1; then
  fail "exact match for another environment must fail closed"
else
  pass "exact match for another environment fails closed"
fi

if release_select_exact "$commit" qa >/dev/null 2>&1; then
  fail "selection without candidates must fail"
else
  pass "selection without candidates fails"
fi

if release_select_exact "not-a-sha" qa "$tmp/exact-new.json" >/dev/null 2>&1; then
  fail "selection with a malformed expected commit must fail"
else
  pass "selection with a malformed expected commit fails"
fi

# Duplicate releases of the same commit with identical content are allowed;
# the newest created_at wins.
make_manifest "$tmp/dup-a.json" qa true "2026-11-30T10:00:00Z" "qa-dup-a"
make_manifest "$tmp/dup-b.json" qa true "2026-11-30T10:30:00Z" "qa-dup-b"
if release_select_exact "$commit" qa "$tmp/dup-a.json" "$tmp/dup-b.json" >/dev/null 2>&1; then
  if [[ "$RELEASE_SELECTED_ID" == "qa-dup-b" ]]; then
    pass "identical duplicate releases resolve to the newest"
  else
    fail "identical duplicate releases resolve to the newest (got $RELEASE_SELECTED_ID)"
  fi
else
  fail "identical duplicate releases resolve to the newest"
fi

# Different content bindings for the same commit are ambiguous and fail closed.
make_manifest "$tmp/diff-content.json" qa true "2026-11-30T10:45:00Z" "qa-diff" identity-service "$commit" "$digest2"
if release_select_exact "$commit" qa "$tmp/dup-a.json" "$tmp/diff-content.json" >/dev/null 2>&1; then
  fail "conflicting content bindings for one commit must fail closed"
else
  pass "conflicting content bindings for one commit fails closed"
fi

# --- Interrupted recovery ----------------------------------------------------
if release_recovery_guard qa-old qa-new qa-old && release_recovery_guard qa-old qa-new qa-new; then
  pass "recovery accepts the captured baseline or this candidate"
else
  fail "recovery accepts the captured baseline or this candidate"
fi
if release_recovery_guard qa-old qa-new qa-other >/dev/null 2>&1 ||
   release_recovery_guard qa-old qa-new None >/dev/null 2>&1; then
  fail "recovery refuses unrelated and missing active pointers"
else
  pass "recovery refuses unrelated and missing active pointers"
fi

# --- release_pointer_plan -----------------------------------------------------
plan="$(release_pointer_plan "qa-new" "")"
if [[ "$plan" == "active qa-new" ]]; then
  pass "pointer plan without an old release emits only active"
else
  fail "pointer plan without an old release emits only active (got: $plan)"
fi

plan="$(release_pointer_plan "qa-new" "qa-old")"
expected=$'previous qa-old\nactive qa-new'
if [[ "$plan" == "$expected" ]]; then
  pass "pointer plan emits previous then active"
else
  fail "pointer plan emits previous then active (got: $plan)"
fi

plan="$(release_pointer_plan "qa-same" "qa-same")"
if [[ "$plan" == "active qa-same" ]]; then
  pass "pointer plan skips previous when the release is unchanged"
else
  fail "pointer plan skips previous when the release is unchanged (got: $plan)"
fi

if release_pointer_plan "" >/dev/null 2>&1; then
  fail "pointer plan without a new release must fail"
else
  pass "pointer plan without a new release fails"
fi

# --- frontend_verify_checksum -------------------------------------------------
echo "payload" >"$tmp/artifact.tgz"
actual_sha="$(sha256sum "$tmp/artifact.tgz" | awk '{print $1}')"
if frontend_verify_checksum "$tmp/artifact.tgz" "$actual_sha" >/dev/null 2>&1; then
  pass "frontend checksum match succeeds"
else
  fail "frontend checksum match succeeds"
fi

if frontend_verify_checksum "$tmp/artifact.tgz" "$digest" >/dev/null 2>&1; then
  fail "frontend checksum mismatch must fail"
else
  pass "frontend checksum mismatch fails"
fi

if frontend_verify_checksum "$tmp/nope.tgz" "$actual_sha" >/dev/null 2>&1; then
  fail "frontend checksum of a missing file must fail"
else
  pass "frontend checksum of a missing file fails"
fi

if frontend_verify_checksum "$tmp/artifact.tgz" "short" >/dev/null 2>&1; then
  fail "frontend checksum with a malformed expected sha must fail"
else
  pass "frontend checksum with a malformed expected sha fails"
fi

# --- service catalog (Sprint 1: identity + reports, loopback only) ------------
if [[ "$(service_loopback_port identity-service)" == "8081" ]]; then
  pass "identity-service loopback port is 8081"
else
  fail "identity-service loopback port is 8081 (got $(service_loopback_port identity-service))"
fi

if [[ "$(service_loopback_port reports-service)" == "8082" ]]; then
  pass "reports-service loopback port is 8082"
else
  fail "reports-service loopback port is 8082 (got $(service_loopback_port reports-service))"
fi

if [[ "$(service_container_port identity-service)" == "8080" ]]; then
  pass "identity-service container port is 8080"
else
  fail "identity-service container port is 8080"
fi

if [[ "$(service_health_path identity-service)" == "/auth/realms/master/.well-known/openid-configuration" ]]; then
  pass "identity-service health path matches KC_HTTP_RELATIVE_PATH=/auth"
else
  fail "identity-service health path matches KC_HTTP_RELATIVE_PATH=/auth"
fi

if [[ "$(service_health_path reports-service)" == "/actuator/health" ]]; then
  pass "reports-service health path is /actuator/health"
else
  fail "reports-service health path is /actuator/health"
fi

if service_catalog_entry search-service >/dev/null 2>&1; then
  fail "search-service must not resolve in the active catalog"
else
  pass "search-service does not resolve in the active catalog"
fi

if service_catalog_entry ghost-service >/dev/null 2>&1; then
  fail "unknown service must not resolve in the catalog"
else
  pass "unknown service does not resolve in the catalog"
fi

if ((failures > 0)); then
  echo "$failures release assertion(s) failed."
  exit 1
fi

echo "All release assertions passed."
