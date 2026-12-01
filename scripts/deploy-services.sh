#!/usr/bin/env bash
# Deploy the HuellaMap application services described by a release manifest.
#
# Usage:
#   deploy-services.sh --environment <qa|prod>
#                      (--manifest-file <path> | --manifest-b64 <base64> | --from-active)
#                      [--project-dir <path>] [--wait-timeout <seconds>]
#                      [--public-url <url>] [--registry <host>]
#                      [--render-only]
#
# Modes:
#   (default)        validate the given manifest, sync the frontend artifact
#                    when the manifest binds one, generate compose.yaml and
#                    deploy/health-check the services over Docker Compose.
#   --from-active    acquire the deploy lock FIRST, then resolve the active
#                    release from SSM Parameter Store and deploy it. Used by
#                    the cloud-init user data so a boot can never race an
#                    overlapping SSM deployment (the lock serializes them).
#                    A missing active release is a successful no-op.
#   --render-only    validate the manifest and generate compose.yaml only:
#                    no Docker, no AWS, no lock, no secrets, no frontend sync.
#                    Used by the test suites to validate the rendered Compose
#                    file with `docker compose config -q`.
#
# Runs on the application instances (Amazon Linux 2023) through AWS SSM Run
# Command and from the cloud-init user data on boot. It never prints secret
# values. Services publish only on 127.0.0.1; the host Nginx entry point on
# port 8080 owns all external traffic and proxies /auth/ and /api/reports/.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

usage() {
  cat <<'USAGE'
Usage: deploy-services.sh --environment <qa|prod>
                          (--manifest-file <path> | --manifest-b64 <base64> | --from-active)
                          [--project-dir <path>] [--wait-timeout <seconds>]
                          [--public-url <url>] [--registry <host>]
                          [--render-only]
USAGE
}

environment=""
manifest_file=""
manifest_b64=""
project_dir="/opt/huellamap/app"
wait_timeout=300
public_url=""
registry_arg=""
from_active=false
render_only=false
secrets_present=false

while [[ $# -gt 0 ]]; do
  case "$1" in
    --environment)
      environment="${2:-}"
      shift 2
      ;;
    --manifest-file)
      manifest_file="${2:-}"
      shift 2
      ;;
    --manifest-b64)
      manifest_b64="${2:-}"
      shift 2
      ;;
    --project-dir)
      project_dir="${2:-}"
      shift 2
      ;;
    --wait-timeout)
      wait_timeout="${2:-}"
      shift 2
      ;;
    --public-url)
      public_url="${2:-}"
      shift 2
      ;;
    --registry)
      registry_arg="${2:-}"
      shift 2
      ;;
    --from-active)
      from_active=true
      shift
      ;;
    --render-only)
      render_only=true
      shift
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    *)
      echo "::error::Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ "$environment" != "qa" && "$environment" != "prod" ]]; then
  echo "::error::--environment must be 'qa' or 'prod'." >&2
  exit 2
fi
manifest_sources=0
[[ -n "$manifest_file" ]] && manifest_sources=$((manifest_sources + 1))
[[ -n "$manifest_b64" ]] && manifest_sources=$((manifest_sources + 1))
[[ "$from_active" == true ]] && manifest_sources=$((manifest_sources + 1))
if ((manifest_sources == 0)); then
  echo "::error::Provide --manifest-file, --manifest-b64 or --from-active." >&2
  exit 2
fi
if ((manifest_sources > 1)); then
  echo "::error::Provide only one of --manifest-file, --manifest-b64 or --from-active." >&2
  exit 2
fi
if [[ "$from_active" == true && "$render_only" == true ]]; then
  echo "::error::--from-active cannot be combined with --render-only." >&2
  exit 2
fi
if ! [[ "$wait_timeout" =~ ^[0-9]+$ ]] || [[ "$wait_timeout" -lt 1 ]]; then
  echo "::error::--wait-timeout must be a positive integer." >&2
  exit 2
fi
if [[ -n "$public_url" && ! "$public_url" =~ ^https?://[^[:space:]]+$ ]]; then
  echo "::error::--public-url must be an http(s) URL without whitespace." >&2
  exit 2
fi
if ! command -v python3 >/dev/null 2>&1; then
  echo "::error::python3 is required for release manifest validation." >&2
  exit 1
fi

# shellcheck source=lib/release.sh
source "$SCRIPT_DIR/lib/release.sh"

www_dir="${HUELLAMAP_WWW_DIR:-/opt/huellamap/www}"
region="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"

mkdir -p "$project_dir"

# --- Shared helpers -----------------------------------------------------------

decode_manifest_b64() {
  if ! printf '%s' "$manifest_b64" | base64 -d >"$manifest_file"; then
    echo "::error::--manifest-b64 is not valid Base64." >&2
    exit 1
  fi
}

# Fills the global service arrays from the manifest, failing closed for any
# service outside the deployment catalog before a single side effect occurs.
resolve_service_arrays() {
  mapfile -t services < <(python3 -c 'import json, sys; print("\n".join(s["name"] for s in json.load(open(sys.argv[1], encoding="utf-8"))["services"]))' "$manifest_file")
  if ((${#services[@]} == 0)); then
    echo "::error::Manifest declares no services." >&2
    exit 1
  fi

  svc_repo=()
  svc_digest=()
  svc_loop=()
  svc_container=()
  svc_health=()

  local service entry loop_port container_port health_path repo_digest repository digest
  for service in "${services[@]}"; do
    if ! entry="$(service_catalog_entry "$service")"; then
      echo "::error::Service '$service' is not in the deployment catalog." >&2
      exit 1
    fi
    read -r loop_port container_port health_path <<<"$entry"
    repo_digest="$(python3 - "$manifest_file" "$service" <<'PY'
import json
import sys

manifest = json.load(open(sys.argv[1], encoding="utf-8"))
name = sys.argv[2]
for service in manifest["services"]:
    if service["name"] == name:
        print(service["repository"], service["digest"])
        break
else:
    sys.exit(1)
PY
)" || {
      echo "::error::Service '$service' is missing from the manifest services list." >&2
      exit 1
    }
    read -r repository digest <<<"$repo_digest"
    svc_repo+=("$repository")
    svc_digest+=("$digest")
    svc_loop+=("$loop_port")
    svc_container+=("$container_port")
    svc_health+=("$health_path")
  done
}

# Writes compose.yaml from the resolved service arrays and the current
# deployment context (registry, secrets, public URL).
render_compose_file() {
  local out="$1"
  {
    echo "services:"
    local i service
    for i in "${!services[@]}"; do
      service="${services[$i]}"
      echo "  ${service}:"
      echo "    image: ${registry}/${svc_repo[$i]}@${svc_digest[$i]}"
      echo "    restart: unless-stopped"
      echo "    environment:"
      echo "      - SPRING_PROFILES_ACTIVE=${environment}"
      if [[ -n "$public_url" ]]; then
        echo "      - HUELLAMAP_PUBLIC_URL=${public_url}"
      fi
      if [[ "$secrets_present" == true ]]; then
        echo "    env_file:"
        echo "      - .app-secrets.env"
      fi
      echo "    ports:"
      echo "      - \"127.0.0.1:${svc_loop[$i]}:${svc_container[$i]}\""
      if [[ "$service" == "identity-service" ]]; then
        echo "    mem_limit: 1024m"
      elif [[ "$service" == "reports-service" ]]; then
        echo "    mem_limit: 768m"
      fi
      echo "    logging:"
      echo "      driver: json-file"
      echo "      options:"
      echo "        max-size: \"10m\""
      echo "        max-file: \"3\""
    done
  } >"$out"
}

resolve_registry() {
  if [[ -n "$registry_arg" ]]; then
    registry="$registry_arg"
  elif registry="$(aws sts get-caller-identity --query Account --output text 2>/dev/null)"; then
    registry="${registry}.dkr.ecr.${region}.amazonaws.com"
  else
    return 1
  fi
}

# Resolves the active release from SSM. The caller must already hold the
# deploy lock so a boot can never read a pointer a concurrent SSM
# deployment is mid-swap of. A missing active release is a successful no-op.
resolve_manifest_from_ssm() {
  if ! command -v aws >/dev/null 2>&1 || ! aws sts get-caller-identity >/dev/null 2>&1; then
    echo "::error::--from-active requires working AWS credentials." >&2
    exit 1
  fi
  local active
  active="$(aws ssm get-parameter --region "$region" \
    --name "/huellamap/${environment}/app/releases/active" \
    --query Parameter.Value --output text 2>/dev/null || true)"
  if [[ -z "$active" || "$active" == "None" ]]; then
    echo "No active application release for $environment; nothing to deploy."
    exit 0
  fi
  manifest_file="$project_dir/release.json"
  if ! aws ssm get-parameter --region "$region" \
    --name "/huellamap/${environment}/app/releases/$active" \
    --query Parameter.Value --output text >"$manifest_file"; then
    echo "::error::Active release $active exists but its manifest could not be read; failing closed." >&2
    exit 1
  fi
  echo "Active release: $active"
}

# --- Render-only mode: validate + generate Compose, nothing else --------------
if [[ "$render_only" == true ]]; then
  if [[ -n "$manifest_b64" ]]; then
    manifest_file="$project_dir/release.json"
    decode_manifest_b64
  fi
  if [[ ! -f "$manifest_file" ]]; then
    echo "::error::Release manifest not found: $manifest_file" >&2
    exit 1
  fi
  manifest_validate "$manifest_file" "$environment" >/dev/null
  resolve_service_arrays

  if ! resolve_registry; then
    registry="000000000000.dkr.ecr.${region}.amazonaws.com"
    echo "::notice::Render-only without AWS credentials; using placeholder registry $registry."
  fi

  compose_file="$project_dir/compose.yaml"
  render_compose_file "$compose_file"
  echo "Render-only: generated $compose_file for release $(python3 -c 'import json, sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["release_id"])' "$manifest_file")."
  exit 0
fi

# --- Resolve the release manifest --------------------------------------------
if [[ "$from_active" == true ]]; then
  # The lock MUST be acquired before the active pointer is read: cloud-init
  # on boot and an overlapping SSM Run Command deploy would otherwise both
  # resolve "active" and race each other on the Compose project.
  exec 9>"$project_dir/.deploy.lock"
  if ! flock -w 600 9; then
    echo "::error::Timed out waiting for the deploy lock in $project_dir." >&2
    exit 1
  fi
  resolve_manifest_from_ssm
else
  if [[ -n "$manifest_b64" ]]; then
    manifest_file="$project_dir/release.json"
    decode_manifest_b64
  fi
  if [[ ! -f "$manifest_file" ]]; then
    echo "::error::Release manifest not found: $manifest_file" >&2
    exit 1
  fi
  exec 9>"$project_dir/.deploy.lock"
  if ! flock -w 600 9; then
    echo "::error::Timed out waiting for the deploy lock in $project_dir." >&2
    exit 1
  fi
fi

manifest_validate "$manifest_file" "$environment" >/dev/null
resolve_service_arrays

# --- Docker and Compose availability -----------------------------------------
if ! command -v curl >/dev/null 2>&1; then
  dnf install -y curl >/dev/null
fi

if ! systemctl is-active --quiet docker; then
  systemctl start docker
fi
systemctl is-active --quiet docker

if ! docker compose version >/dev/null 2>&1; then
  echo "Docker Compose plugin missing; installing pinned release v2.29.7..."
  mkdir -p /usr/local/lib/docker/cli-plugins
  curl -fsSL -o /usr/local/lib/docker/cli-plugins/docker-compose \
    https://github.com/docker/compose/releases/download/v2.29.7/docker-compose-linux-x86_64
  chmod +x /usr/local/lib/docker/cli-plugins/docker-compose
  docker compose version >/dev/null
fi

# --- Service secrets (optional, never printed) --------------------------------
secrets_file="$project_dir/.app-secrets.env"
: >"$secrets_file"
chmod 600 "$secrets_file"
for service in "${services[@]}"; do
  secret_path="/huellamap/${environment}/app/secrets/${service}"
  if secret_value="$(aws ssm get-parameter --name "$secret_path" --with-decryption \
    --query Parameter.Value --output text 2>/dev/null)"; then
    while IFS= read -r line; do
      [[ -z "$line" ]] && continue
      if [[ ! "$line" =~ ^[A-Za-z_][A-Za-z0-9_]*= ]]; then
        echo "::error::Secret parameter $secret_path contains a malformed line; refusing to deploy." >&2
        rm -f "$secrets_file"
        exit 1
      fi
      printf '%s\n' "$line" >>"$secrets_file"
    done <<<"$secret_value"
    secrets_present=true
    echo "Loaded secrets for $service from $secret_path (values not logged)."
  fi
done
if [[ "$secrets_present" != true ]]; then
  rm -f "$secrets_file"
fi

# --- Frontend artifact sync (optional, checksum-verified, atomic swap) --------
frontend_read="$(python3 - "$manifest_file" <<'PY'
import json
import sys

frontend = json.load(open(sys.argv[1], encoding="utf-8")).get("frontend")
if isinstance(frontend, dict):
    print("\t".join([frontend["bucket"], frontend["key"], frontend["sha256"]]))
PY
)"
if [[ -n "$frontend_read" ]]; then
  IFS=$'\t' read -r frontend_bucket frontend_key frontend_sha <<<"$frontend_read"

  mkdir -p "$www_dir"
  stage_dir="$(mktemp -d "${project_dir}/.www-stage.XXXXXX")"
  trap 'rm -rf "$stage_dir"' EXIT

  synced=false
  for attempt in 1 2 3; do
    if aws s3 cp "s3://${frontend_bucket}/${frontend_key}" "$stage_dir/frontend.tgz" >/dev/null 2>&1; then
      synced=true
      break
    fi
    echo "Frontend download attempt $attempt/3 failed; retrying..."
    sleep $((attempt * 2))
  done
  if [[ "$synced" != true ]]; then
    echo "::error::Could not download s3://${frontend_bucket}/${frontend_key} after 3 attempts." >&2
    exit 1
  fi

  if ! frontend_verify_checksum "$stage_dir/frontend.tgz" "$frontend_sha" >/dev/null; then
    echo "::error::Frontend artifact checksum mismatch; refusing to swap www." >&2
    exit 1
  fi

  mkdir -p "$stage_dir/www"
  if ! tar -xzf "$stage_dir/frontend.tgz" -C "$stage_dir/www"; then
    echo "::error::Frontend artifact is not a valid tar.gz archive." >&2
    exit 1
  fi
  if [[ ! -f "$stage_dir/www/index.html" ]]; then
    echo "::error::Frontend artifact has no index.html; refusing to swap www." >&2
    exit 1
  fi
  printf '%s' "$frontend_sha" >"$stage_dir/www/.release"

  # Atomic swap: the web root is only ever replaced as a whole.
  rm -rf "${www_dir}.old"
  if [[ -d "$www_dir" ]]; then
    mv "$www_dir" "${www_dir}.old"
  fi
  mv "$stage_dir/www" "$www_dir"
  rm -rf "${www_dir}.old"
  echo "Frontend synced to $www_dir (release ${frontend_sha})."
else
  mkdir -p "$www_dir"
fi

if [[ -n "$public_url" ]]; then
  printf '%s\n' "$public_url" >"$www_dir/.public-url"
fi

# --- Compose file -------------------------------------------------------------
if ! resolve_registry; then
  echo "::error::Could not resolve the ECR registry from the caller identity." >&2
  exit 1
fi

compose_file="$project_dir/compose.yaml"
render_compose_file "$compose_file"

# --- Apply the release --------------------------------------------------------
compose_args=(
  --project-name "huellamap-${environment}-app"
  --project-directory "$project_dir"
  --file "$compose_file"
)

docker compose "${compose_args[@]}" up -d --remove-orphans --wait --wait-timeout "$wait_timeout"

# --- Bounded health verification ----------------------------------------------
deadline=$(($(date +%s) + wait_timeout))
failed=0
for i in "${!services[@]}"; do
  service="${services[$i]}"
  url="http://127.0.0.1:${svc_loop[$i]}${svc_health[$i]}"
  status="missing"
  code="000"
  ok=false
  while :; do
    cid="$(docker compose "${compose_args[@]}" ps -q "$service" 2>/dev/null || true)"
    status="missing"
    if [[ -n "$cid" ]]; then
      status="$(docker inspect -f '{{.State.Status}}' "$cid" 2>/dev/null || echo missing)"
    fi
    code="$(curl -s -o /dev/null -w '%{http_code}' -m 5 "$url" 2>/dev/null || true)"
    [[ -z "$code" ]] && code="000"
    if [[ "$status" == "running" && "$code" =~ ^[23][0-9][0-9]$ ]]; then
      echo "Service $service: running, HTTP $code on $url"
      ok=true
      break
    fi
    if (($(date +%s) >= deadline)); then
      break
    fi
    echo "Service $service: waiting (state=$status, http=$code)..."
    sleep 5
  done
  if [[ "$ok" != true ]]; then
    echo "::error::Service $service failed health verification within ${wait_timeout}s (state=$status, http=$code)." >&2
    docker compose "${compose_args[@]}" ps >&2 || true
    failed=1
  fi
done

if ((failed != 0)); then
  echo "::error::One or more services failed deployment verification." >&2
  exit 1
fi

# The Nginx entry point on 8080 must answer before the deployment is declared
# successful: it is the only surface the load balancer probes.
entry_code="$(curl -s -o /dev/null -w '%{http_code}' -m 5 http://127.0.0.1:8080/health 2>/dev/null || true)"
if [[ "$entry_code" != "200" ]]; then
  echo "::error::Nginx entry point http://127.0.0.1:8080/health did not return 200 (got ${entry_code:-000})." >&2
  exit 1
fi
echo "Nginx entry point: HTTP 200 on http://127.0.0.1:8080/health"

release_id="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["release_id"])' "$manifest_file")"
echo "Deployment of release ${release_id} to ${environment} completed successfully."
