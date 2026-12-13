#!/usr/bin/env bash
# Shared application-release helpers for HuellaMap CI/CD workflows and scripts.
# Requirements: python3 (AL2023, GitHub-hosted Ubuntu runners, local WSL).

# --- Service catalog (Sprint 1: identity + reports only) ----------------------
#
# service_catalog_entry <service> -> "<loopback_port> <container_port> <health_path>"
#
# Services publish ONLY on 127.0.0.1 behind the host Nginx entry on port 8080,
# so there is no host-port conflict. Search Service is deferred to a future
# sprint: its ECR repository and Elasticsearch infrastructure remain, but it is
# intentionally absent from the active catalog.
service_catalog_entry() {
  case "$1" in
    identity-service)
      # Keycloak: readiness via the well-known OpenID config of the master
      # realm, prefixed with /auth because KC_HTTP_RELATIVE_PATH=/auth (the
      # reverse proxy preserves the URI when proxying to 127.0.0.1:8081).
      printf '%s' "8081 8080 /auth/realms/master/.well-known/openid-configuration"
      ;;
    reports-service)
      printf '%s' "8082 8080 /actuator/health"
      ;;
    *)
      return 1
      ;;
  esac
}

service_loopback_port() {
  local entry
  entry="$(service_catalog_entry "$1")" || return 1
  printf '%s' "${entry%% *}"
}

service_container_port() {
  local entry
  entry="$(service_catalog_entry "$1")" || return 1
  # shellcheck disable=SC2086
  set -- ${entry}
  printf '%s' "$2"
}

service_health_path() {
  local entry
  entry="$(service_catalog_entry "$1")" || return 1
  # shellcheck disable=SC2086
  set -- ${entry}
  printf '%s' "$3"
}

# --- Durable RDS cutover activation -------------------------------------------
#
# A service-specific activation marker lives in SSM Parameter Store so that a
# replacement EC2 host and every later release apply the approved managed
# database override instead of the previous database configuration.
#
# The marker is absent before cutover. Once present it is mandatory: an
# unreadable, malformed, or incomplete marker aborts the deployment rather than
# silently falling back. The marker contains no secret values. The password is
# read at deploy time from the referenced SecureString, and the public RDS CA
# bundle is fetched from the audited AWS trust store and checked against a
# pinned SHA-256 fingerprint.

RDS_CA_URL="${RDS_CA_URL:-https://truststore.pki.rds.amazonaws.com/us-east-1/us-east-1-bundle.pem}"
RDS_ACTIVATION_OVERRIDE=""
RDS_ACTIVATION_CA=""

rds_activation_parameter() {
  local environment="${1:-}"
  local service="${2:-}"
  printf '/huellamap/%s/rds/activation/%s' "$environment" "$service"
}

rds_activation_password_env() {
  case "${1:-}" in
    identity-service) printf 'HM36_RDS_IDENTITY_SERVICE_DB_PASSWORD' ;;
    reports-service) printf 'HM36_RDS_REPORTS_SERVICE_DB_PASSWORD' ;;
    *) return 1 ;;
  esac
}

rds_activation_ca_env() {
  case "${1:-}" in
    identity-service) printf 'HM36_RDS_IDENTITY_SERVICE_CA_FILE' ;;
    reports-service) printf 'HM36_RDS_REPORTS_SERVICE_CA_FILE' ;;
    *) return 1 ;;
  esac
}

# rds_activation_prepare <environment> <service> <runtime_dir>
#
# Returns 0 when an activation was applied (RDS_ACTIVATION_OVERRIDE is set and
# the password/CA environment variables are exported), 1 when the service is
# not activated, and 2 on any failure that must stop the deployment.
rds_activation_prepare() {
  local environment="${1:-}"
  local service="${2:-}"
  local runtime_dir="${3:-}"
  local parameter error_file value metadata override_path ca_path
  local password_parameter password password_env ca_env

  if [[ -z "$environment" || -z "$service" || -z "$runtime_dir" ]]; then
    echo "::error::rds_activation_prepare requires environment, service and runtime directory." >&2
    return 2
  fi
  if ! password_env="$(rds_activation_password_env "$service")" ||
    ! ca_env="$(rds_activation_ca_env "$service")"; then
    echo "::error::No RDS activation contract exists for service '$service'." >&2
    return 2
  fi

  parameter="$(rds_activation_parameter "$environment" "$service")"
  error_file="$(mktemp)"
  if ! value="$(aws ssm get-parameter --region "$region" --name "$parameter" \
    --query Parameter.Value --output text 2>"$error_file")"; then
    if grep -qi 'ParameterNotFound' "$error_file"; then
      rm -f "$error_file"
      return 1
    fi
    echo "::error::RDS activation state for $service could not be read; refusing to fall back to the previous database configuration." >&2
    sed 's/^/  /' "$error_file" >&2 || true
    rm -f "$error_file"
    return 2
  fi
  rm -f "$error_file"

  # shellcheck disable=SC2016
  if ! metadata="$(python3 - "$value" "$service" "$runtime_dir" \
    "$password_env" "$ca_env" "$RDS_CA_URL" <<'PY'
import hashlib
import json
import os
import sys
import urllib.request

raw_document, service, runtime_dir, password_env, ca_env, ca_url = sys.argv[1:7]
document = json.loads(raw_document)

def reject():
    sys.exit(3)

if not isinstance(document, dict) or document.get("schema") != 1 or document.get("service") != service:
    reject()
purpose = document.get("purpose")
if purpose not in ("pilot", "cutover"):
    reject()
database = document.get("database")
if database not in ("keycloak", "reports"):
    reject()
expected_password = "/huellamap/qa/rds/%s/%s/DB_PASSWORD" % (purpose, database)
if document.get("password_parameter") != expected_password:
    reject()
if document.get("ca_url") != ca_url:
    reject()
fingerprint = document.get("ca_sha256")
if not isinstance(fingerprint, str) or len(fingerprint) != 64:
    reject()

override = document.get("override")
if not isinstance(override, dict):
    reject()
services = override.get("services")
if not isinstance(services, dict) or set(services) != {service}:
    reject()
block = services[service]
if not isinstance(block, dict):
    reject()
environment = block.get("environment")
if not isinstance(environment, dict):
    reject()

role = database if purpose == "cutover" else database + "_" + purpose
url_key, user_key, password_key = (
    ("KC_DB_URL", "KC_DB_USERNAME", "KC_DB_PASSWORD")
    if service == "identity-service"
    else ("REPORTS_DB_URL", "REPORTS_DB_USER", "REPORTS_DB_PASSWORD")
)
url = environment.get(url_key, "")
if not isinstance(url, str) or not url.startswith("jdbc:postgresql://") or not url.split("?", 1)[0].endswith("/" + role):
    reject()
if "sslmode=verify-full" not in url or "sslrootcert=" not in url:
    reject()
if environment.get(user_key) != role:
    reject()
placeholder = "${%s:?pass the service-specific SecureString to Compose}" % password_env
if environment.get(password_key) != placeholder:
    reject()
volumes = block.get("volumes")
ca_placeholder = "${%s:?stage the RDS CA bundle}" % ca_env
if not isinstance(volumes, list) or not any(
    isinstance(volume, dict) and volume.get("source") == ca_placeholder for volume in volumes
):
    reject()

with urllib.request.urlopen(ca_url, timeout=20) as response:
    ca = response.read(1_000_000)
if b"-----BEGIN CERTIFICATE-----" not in ca:
    reject()
if hashlib.sha256(ca).hexdigest() != fingerprint:
    print("The pinned RDS CA fingerprint does not match the AWS trust store.", file=sys.stderr)
    sys.exit(4)

os.makedirs(runtime_dir, mode=0o700, exist_ok=True)
os.chmod(runtime_dir, 0o700)
ca_path = os.path.join(runtime_dir, service + ".pem")
with open(ca_path, "wb") as stream:
    stream.write(ca)
os.chmod(ca_path, 0o644)
override_path = os.path.join(runtime_dir, service + ".override.json")
with open(override_path, "w", encoding="utf-8", newline="\n") as stream:
    json.dump(override, stream, indent=2, sort_keys=True)
    stream.write("\n")
os.chmod(override_path, 0o600)
print(json.dumps({
    "override": override_path,
    "ca": ca_path,
    "password_parameter": expected_password,
}))
PY
  )"; then
    echo "::error::RDS activation state for $service is invalid; refusing to fall back to the previous database configuration." >&2
    return 2
  fi

  override_path="$(printf '%s' "$metadata" | python3 -c 'import json, sys; print(json.load(sys.stdin)["override"])')" || return 2
  ca_path="$(printf '%s' "$metadata" | python3 -c 'import json, sys; print(json.load(sys.stdin)["ca"])')" || return 2
  password_parameter="$(printf '%s' "$metadata" | python3 -c 'import json, sys; print(json.load(sys.stdin)["password_parameter"])')" || return 2

  if ! password="$(aws ssm get-parameter --region "$region" --name "$password_parameter" \
    --with-decryption --query Parameter.Value --output text 2>/dev/null)"; then
    echo "::error::The RDS activation password for $service is unavailable; refusing to fall back to the previous database configuration." >&2
    return 2
  fi
  if [[ ! "$password" =~ ^[a-f0-9]{64}$ ]]; then
    echo "::error::The RDS activation password for $service is malformed; refusing to start." >&2
    unset password
    return 2
  fi

  export "${password_env}=${password}"
  export "${ca_env}=${ca_path}"
  unset password
  RDS_ACTIVATION_OVERRIDE="$override_path"
  RDS_ACTIVATION_CA="$ca_path"
  return 0
}

# --- Manifest validation ------------------------------------------------------
#
# manifest_validate <file> <expected_environment>
#
# Fails closed on structural problems, secret-like keys, and a malformed
# optional `frontend` binding (bucket + key + sha256). Manifests are stored in
# SSM Parameter Store and must stay sensitive-free. A manifest without a
# `frontend` object is valid (backend-only release).
manifest_validate() {
  local file="${1:-}"
  local expected_env="${2:-}"

  if [[ -z "${file}" || -z "${expected_env}" ]]; then
    echo "::error::manifest_validate requires <file> and <environment>." >&2
    return 1
  fi
  if [[ ! -f "${file}" ]]; then
    echo "::error::Release manifest not found: ${file}" >&2
    return 1
  fi

  python3 - "${file}" "${expected_env}" <<'PY'
import json
import re
import sys

path, expected_env = sys.argv[1], sys.argv[2]

try:
    raw = open(path, encoding="utf-8").read()
except OSError as exc:
    print(f"::error::Cannot read manifest {path}: {exc}", file=sys.stderr)
    sys.exit(1)

if re.search(r'"(?:password|passwd|secret|token|api[_-]?key)"\s*:', raw, re.IGNORECASE):
    print(
        f"::error::Manifest {path} contains a secret-like key; "
        "release manifests must not carry secrets.",
        file=sys.stderr,
    )
    sys.exit(1)

try:
    manifest = json.loads(raw)
except json.JSONDecodeError as exc:
    print(f"::error::Manifest {path} is not valid JSON: {exc}", file=sys.stderr)
    sys.exit(1)

errors = []

if manifest.get("schema") != 1:
    errors.append("schema must be 1")

if manifest.get("environment") != expected_env:
    errors.append(f"environment must be '{expected_env}'")

release_id = manifest.get("release_id", "")
if not isinstance(release_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", release_id):
    errors.append("release_id must match [A-Za-z0-9][A-Za-z0-9_-]*")

source_commit = manifest.get("source_commit", "")
if not isinstance(source_commit, str) or not re.fullmatch(r"[0-9a-f]{40}", source_commit):
    errors.append("source_commit must be a full 40-character lowercase commit SHA")

created_at = manifest.get("created_at", "")
if not isinstance(created_at, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", created_at):
    errors.append("created_at must be an ISO-8601 UTC timestamp")

services = manifest.get("services")
if not isinstance(services, list) or not services:
    errors.append("services must be a non-empty array")
else:
    for service in services:
        if not isinstance(service, dict):
            errors.append("each services[] entry must be an object")
            continue
        name = service.get("name", "")
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9-]+", name):
            errors.append(f"invalid service name: {name!r}")
        repository = service.get("repository", "")
        if not isinstance(repository, str) or not re.fullmatch(r"huellamap/[a-z0-9-]+", repository):
            errors.append(f"invalid repository for service {name!r}: {repository!r}")
        digest = service.get("digest", "")
        if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            errors.append(f"invalid image digest for service {name!r}")

validated = manifest.get("validated")
if not isinstance(validated, bool):
    errors.append("validated must be a boolean")
elif validated:
    validated_at = manifest.get("validated_at")
    if not isinstance(validated_at, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", validated_at):
        errors.append("validated_at must be an ISO-8601 UTC timestamp for a validated release")
    gates = manifest.get("quality_gates")
    if not isinstance(gates, dict):
        errors.append("validated releases require immutable quality_gates evidence")
    else:
        for gate in ("unit", "functional", "load", "e2e"):
            if gates.get(gate) != "passed":
                errors.append(f"quality_gates.{gate} must be 'passed'")
        if gates.get("source_commit") != source_commit:
            errors.append("quality_gates.source_commit must match source_commit")
        if gates.get("release_id") != release_id:
            errors.append("quality_gates.release_id must match release_id")
        run_id = gates.get("workflow_run_id")
        if not re.fullmatch(r"[1-9][0-9]*", str(run_id)):
            errors.append("quality_gates.workflow_run_id must be a positive Actions run id")

frontend = manifest.get("frontend")
if frontend is not None:
    if not isinstance(frontend, dict):
        errors.append("frontend must be an object when present")
    else:
        bucket = frontend.get("bucket", "")
        if not isinstance(bucket, str) or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket):
            errors.append(f"invalid frontend bucket: {bucket!r}")
        key = frontend.get("key", "")
        if not isinstance(key, str) or not key or key.startswith("/") or ".." in key.split("/"):
            errors.append(f"invalid frontend key: {key!r}")
        sha256 = frontend.get("sha256", "")
        if not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", sha256):
            errors.append("frontend.sha256 must be 64 lowercase hex characters")

if errors:
    for error in errors:
        print(f"::error::Manifest {path}: {error}", file=sys.stderr)
    sys.exit(1)

print(f"Manifest {path} is valid for environment '{expected_env}'.")
PY
}

# --- Exact release selection (production promotion) ---------------------------
#
# release_select_exact <expected_source_commit> <expected_environment> <manifest>...
#
# Selects the validated release whose source_commit EQUALS the QA revision
# approved in the promotion pull request (never ancestry heuristics). Fails
# closed when: no candidates exist (missing), no validated release exists for
# the exact commit (missing), the newest exact match is unvalidated
# (incompatible), or exact matches disagree on content binding (ambiguous).
# Duplicate releases of one commit with identical content bindings are safe
# (ECR immutable tags + verified digests); the newest created_at wins.
#
# Sets RELEASE_SELECTED_ID and RELEASE_SELECTED_FILE on success.
RELEASE_SELECTED_ID=""
RELEASE_SELECTED_FILE=""

release_select_exact() {
  local expected_commit="${1:-}"
  local expected_env="${2:-}"
  shift 2
  RELEASE_SELECTED_ID=""
  RELEASE_SELECTED_FILE=""

  if [[ ! "${expected_commit}" =~ ^[0-9a-f]{40}$ ]]; then
    echo "::error::release_select_exact requires a full 40-character QA source commit (got '${expected_commit}')." >&2
    return 1
  fi
  if [[ -z "${expected_env}" || $# -eq 0 ]]; then
    echo "::error::release_select_exact requires <environment> and at least one manifest." >&2
    return 1
  fi

  local LC_ALL=C
  local candidate parsed commit validated created release_id binding_id
  local -A bindings=()
  local -A binding_example=()
  local -A newest_key=()
  local -A newest_file=()
  local -A newest_id=()
  local newest_any_created=""
  local newest_any_validated=""
  local parseable=0 total=0

  for candidate in "$@"; do
    [[ -f "${candidate}" ]] || continue
    total=$((total + 1))
    if ! parsed="$(python3 - "${candidate}" <<'PY'
import json
import sys

try:
    manifest = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    sys.exit(1)
services = manifest.get("services")
if not isinstance(services, list):
    sys.exit(1)
binding = {
    "digests": sorted(s.get("digest", "") for s in services),
    "frontend": (manifest.get("frontend") or {}).get("sha256"),
}
print(
    "\t".join(
        [
            str(manifest.get("source_commit", "")),
            str(manifest.get("validated")),
            str(manifest.get("created_at", "")),
            str(manifest.get("release_id", "")),
            json.dumps(binding, sort_keys=True),
        ]
    )
)
PY
    )"; then
      continue
    fi
    parseable=$((parseable + 1))
    IFS=$'\t' read -r commit validated created release_id binding_id <<<"$parsed"
    [[ "${commit}" == "${expected_commit}" ]] || continue

    # A newer failed/unvalidated attempt for this commit blocks promotion.
    if [[ -z "${newest_any_created}" || "${created}" > "${newest_any_created}" ]]; then
      newest_any_created="${created}"
      newest_any_validated="${validated}"
    fi

    if [[ "${validated}" != "True" ]]; then
      continue
    fi

    if [[ -z "${bindings[$binding_id]+x}" ]]; then
      bindings["$binding_id"]=1
      binding_example["$binding_id"]="${candidate}"
    fi

    if [[ -z "${newest_key[$binding_id]+x}" || "${created}" > "${newest_key[$binding_id]}" ]]; then
      newest_key["$binding_id"]="${created}"
      newest_file["$binding_id"]="${candidate}"
      newest_id["$binding_id"]="${parsed}"
    fi
  done

  if [[ -n "${newest_any_created}" && "${newest_any_validated}" != "True" ]]; then
    echo "::error::Newest release for ${expected_commit} is not validated (created ${newest_any_created}); promotion fails closed (incompatible release)." >&2
    return 1
  fi

  if ((${#newest_id[@]} == 0)); then
    if ((total == 0)); then
      echo "::error::No release manifest candidates found; promotion fails closed (missing release for ${expected_commit})." >&2
    elif ((parseable == 0)); then
      echo "::error::Every release manifest candidate is unparseable; promotion fails closed (incompatible release)." >&2
    else
      echo "::error::No validated QA release exists for the exact approved revision ${expected_commit}; promotion fails closed (missing release)." >&2
    fi
    return 1
  fi

  if ((${#newest_id[@]} > 1)); then
    local binding_id details=""
    for binding_id in "${!newest_id[@]}"; do
      details+="${details:+; }${binding_example[$binding_id]}"
    done
    echo "::error::Ambiguous promotion: validated releases for ${expected_commit} do not share the same content binding (${details}). Promotion fails closed." >&2
    return 1
  fi

  local selected_binding="${!newest_id[@]}"
  local selected_file="${newest_file[$selected_binding]}"
  IFS=$'\t' read -r _ _ _ selected_release_id _ <<<"${newest_id[$selected_binding]}"

  if ! manifest_validate "${selected_file}" "${expected_env}" >/dev/null; then
    echo "::error::Selected release manifest ${selected_file} is incompatible; promotion fails closed." >&2
    return 1
  fi

  RELEASE_SELECTED_FILE="${selected_file}"
  RELEASE_SELECTED_ID="${selected_release_id}"
  echo "Selected exact release ${RELEASE_SELECTED_ID} for QA revision ${expected_commit} from ${selected_file}"
}

# --- Release pointer planning -------------------------------------------------
#
# Check that recovery cannot overwrite a release published by another operation.
release_recovery_guard() {
  local baseline="$1" candidate="$2" active="$3" id
  for id in "$baseline" "$candidate" "$active"; do
    if [[ ! "$id" =~ ^[A-Za-z0-9._-]+$ || "$id" == "None" ]]; then
      echo "::error::Invalid release ID for QA recovery." >&2
      return 1
    fi
  done
  if [[ "$active" != "$baseline" && "$active" != "$candidate" ]]; then
    echo "::error::Active release is unrelated to this recovery; stop and review." >&2
    return 1
  fi
}

# release_pointer_plan <new_active_release_id> [old_active_release_id]
#
# Prints ordered SSM pointer updates as "<action> <release_id>" lines:
#   previous <old>   (only when there is an old active release to retain)
#   active <new>     (always)
# Callers write the parameters from the printed plan so a failed deployment
# can never leave a partially activated release behind.
release_pointer_plan() {
  local new_active="${1:-}"
  local old_active="${2:-}"

  if [[ -z "${new_active}" ]]; then
    echo "::error::release_pointer_plan requires a new active release id." >&2
    return 1
  fi
  if [[ -n "${old_active}" && "${old_active}" != "${new_active}" ]]; then
    printf 'previous %s\n' "${old_active}"
  fi
  printf 'active %s\n' "${new_active}"
}

# --- Frontend artifact integrity ---------------------------------------------
#
# frontend_verify_checksum <file> <expected_sha256>
# Fails closed when the artifact does not match the checksum bound in the
# release manifest (QA builds, promotions, and instance sync).
frontend_verify_checksum() {
  local file="${1:-}"
  local expected="${2:-}"

  if [[ -z "${file}" || ! -f "${file}" ]]; then
    echo "::error::frontend_verify_checksum: artifact file not found: ${file:-<unset>}" >&2
    return 1
  fi
  if [[ ! "${expected}" =~ ^[0-9a-f]{64}$ ]]; then
    echo "::error::frontend_verify_checksum: expected sha256 must be 64 lowercase hex characters." >&2
    return 1
  fi
  local actual
  actual="$(sha256sum "${file}" | awk '{print $1}')"
  if [[ "${actual}" != "${expected}" ]]; then
    echo "::error::Frontend artifact checksum mismatch for ${file}: expected ${expected}, got ${actual}." >&2
    return 1
  fi
  echo "Frontend artifact checksum verified for ${file}."
}

# QA Identity uses an explicit marker so a missing or unreadable value
# cannot start a second database writer after compute migration.
qa_compute_target() {
  local service="${1:?service required}"
  case "$service" in identity-service|reports-service) ;; *) return 1 ;; esac
  local target
  if ! target="$(aws ssm get-parameter --region us-east-1 \
      --name "/huellamap/qa/compute/activation/$service" \
      --query Parameter.Value --output text 2>/dev/null)"; then
    echo "::error::QA $service compute activation is unavailable." >&2
    return 1
  fi
  case "$target" in
    ec2|ecs) printf '%s\n' "$target" ;;
    *)
      echo "::error::QA $service compute activation is invalid." >&2
      return 1
      ;;
  esac
}

qa_identity_compute_target() {
  qa_compute_target identity-service
}
