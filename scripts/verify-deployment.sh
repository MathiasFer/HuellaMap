#!/usr/bin/env bash
# Verify a deployed HuellaMap application release against its manifest.
#
# Usage:
#   verify-deployment.sh --environment <qa|prod>
#                        (--manifest-file <path> | --manifest-b64 <base64>)
#                        [--project-dir <path>] [--timeout <seconds>]
#
# Checks, in order:
#   1. the frontend release marker (.release in the web root) matches the
#      checksum bound in the manifest when the manifest binds a frontend;
#   2. the host Nginx entry point (listening on :8080 on all interfaces so the
#      ALB reaches it over the private network interface; probed locally via
#      127.0.0.1) answers /health with 200;
#   3. per service: the Compose container exists and is running, and the
#      catalog health endpoint on its loopback port answers with HTTP 2xx/3xx
#      within the timeout.
# ALB target health is verified separately by the deployment workflow via
# elasticloadbalancing:DescribeTargetHealth.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

usage() {
  cat <<'USAGE'
Usage: verify-deployment.sh --environment <qa|prod>
                            (--manifest-file <path> | --manifest-b64 <base64>)
                            [--project-dir <path>] [--timeout <seconds>] [--frontend-only]
USAGE
}

environment=""
manifest_file=""
manifest_b64=""
project_dir="/opt/huellamap/app"
timeout_seconds=300
frontend_only=false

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
    --timeout)
      timeout_seconds="${2:-}"
      shift 2
      ;;
    --frontend-only)
      frontend_only=true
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
if [[ -z "$manifest_file" && -z "$manifest_b64" ]]; then
  echo "::error::Provide --manifest-file or --manifest-b64." >&2
  exit 2
fi
if [[ -n "$manifest_file" && -n "$manifest_b64" ]]; then
  echo "::error::Provide only one of --manifest-file or --manifest-b64." >&2
  exit 2
fi
if ! [[ "$timeout_seconds" =~ ^[0-9]+$ ]] || [[ "$timeout_seconds" -lt 1 ]]; then
  echo "::error::--timeout must be a positive integer." >&2
  exit 2
fi
if ! command -v python3 >/dev/null 2>&1; then
  echo "::error::python3 is required for release manifest validation." >&2
  exit 1
fi

work_dir="$(mktemp -d)"
trap 'rm -rf "$work_dir"' EXIT

if [[ -n "$manifest_b64" ]]; then
  manifest_file="$work_dir/release.json"
  if ! printf '%s' "$manifest_b64" | base64 -d >"$manifest_file"; then
    echo "::error::--manifest-b64 is not valid Base64." >&2
    exit 1
  fi
fi
if [[ ! -f "$manifest_file" ]]; then
  echo "::error::Release manifest not found: $manifest_file" >&2
  exit 1
fi

# shellcheck source=lib/release.sh
source "$SCRIPT_DIR/lib/release.sh"

manifest_validate "$manifest_file" "$environment" >/dev/null

if [[ "$frontend_only" == true ]]; then
  services=()
else
  mapfile -t services < <(python3 -c 'import json, sys; print("\n".join(s["name"] for s in json.load(open(sys.argv[1], encoding="utf-8"))["services"]))' "$manifest_file")
  if ((${#services[@]} == 0)); then
    echo "::error::Manifest declares no services." >&2
    exit 1
  fi
fi

declare -a svc_loop svc_health
for service in "${services[@]}"; do
  if ! entry="$(service_catalog_entry "$service")"; then
    echo "::error::Service '$service' is not in the deployment catalog." >&2
    exit 1
  fi
  read -r loop_port _container_port health_path <<<"$entry"
  svc_loop+=("$loop_port")
  svc_health+=("$health_path")
done

www_dir="${HUELLAMAP_WWW_DIR:-/opt/huellamap/www}"
deadline=$(($(date +%s) + timeout_seconds))

# --- Frontend release marker (fail fast, before any network check) ------------
if python3 - "$manifest_file" <<'PY' >/dev/null
import json
import sys

frontend = json.load(open(sys.argv[1], encoding="utf-8")).get("frontend")
sys.exit(0 if isinstance(frontend, dict) else 1)
PY
then
  expected_sha="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["frontend"]["sha256"])' "$manifest_file")"
  marker_file="$www_dir/.release"
  if [[ ! -f "$marker_file" ]]; then
    echo "VERIFY FAIL frontend marker=$marker_file missing expected=$expected_sha"
    echo "::error::Frontend release marker $marker_file is missing; the web root was not synced." >&2
    exit 1
  fi
  actual_sha="$(tr -d '[:space:]' <"$marker_file")"
  if [[ "$actual_sha" != "$expected_sha" ]]; then
    echo "VERIFY FAIL frontend marker=$marker_file expected=$expected_sha actual=$actual_sha"
    echo "::error::Frontend release marker mismatch: expected $expected_sha, found $actual_sha." >&2
    exit 1
  fi
  echo "VERIFY PASS frontend marker=$marker_file sha256=$actual_sha"
fi

# --- Host Nginx entry point on 8080 -------------------------------------------
entry_code="000"
while :; do
  entry_code="$(curl -s -o /dev/null -w '%{http_code}' -m 5 http://127.0.0.1:8080/health 2>/dev/null || true)"
  [[ -z "$entry_code" ]] && entry_code="000"
  if [[ "$entry_code" == "200" ]]; then
    echo "VERIFY PASS entry=nginx url=http://127.0.0.1:8080/health http=200"
    break
  fi
  if (($(date +%s) >= deadline)); then
    echo "VERIFY FAIL entry=nginx url=http://127.0.0.1:8080/health http=$entry_code"
    echo "::error::Nginx entry point did not answer /health with 200 within ${timeout_seconds}s." >&2
    exit 1
  fi
  echo "VERIFY WAIT entry=nginx url=http://127.0.0.1:8080/health http=$entry_code"
  sleep 5
done

project_name="huellamap-${environment}-app"
compose_args=(
  --project-name "$project_name"
  --project-directory "$project_dir"
)
failed=0

for i in "${!services[@]}"; do
  service="${services[$i]}"
  if [[ "$environment" == "qa" ]]; then
    target="$(qa_compute_target "$service")" || exit 1
    if [[ "$target" == "ecs" ]]; then
      case "$service" in
        identity-service) path=/auth/realms/huellamap/.well-known/openid-configuration ;;
        reports-service) path=/api/reports ;;
        *) exit 1 ;;
      esac
      if curl -fsS --max-time 8 -o /dev/null "https://qa.huellamap.dynv6.net$path"; then
        echo "VERIFY PASS service=$service compute=ecs canonical-route"
      else
        echo "VERIFY FAIL service=$service compute=ecs canonical-route"
        failed=1
      fi
      continue
    fi
  fi
  url="http://127.0.0.1:${svc_loop[$i]}${svc_health[$i]}"
  status="missing"
  code="000"
  restarts="?"
  ok=false
  while :; do
    cid="$(docker compose "${compose_args[@]}" ps -q "$service" 2>/dev/null || true)"
    status="missing"
    restarts="?"
    if [[ -n "$cid" ]]; then
      status="$(docker inspect -f '{{.State.Status}}' "$cid" 2>/dev/null || echo missing)"
      restarts="$(docker inspect -f '{{.RestartCount}}' "$cid" 2>/dev/null || echo '?')"
    fi
    code="$(curl -s -o /dev/null -w '%{http_code}' -m 5 "$url" 2>/dev/null || true)"
    [[ -z "$code" ]] && code="000"
    if [[ "$status" == "running" && "$code" =~ ^[23][0-9][0-9]$ ]]; then
      echo "VERIFY PASS service=$service state=$status restarts=$restarts http=$code url=$url"
      ok=true
      break
    fi
    if (($(date +%s) >= deadline)); then
      break
    fi
    echo "VERIFY WAIT service=$service state=$status restarts=$restarts http=$code url=$url"
    sleep 5
  done
  if [[ "$ok" != true ]]; then
    echo "VERIFY FAIL service=$service state=$status restarts=$restarts http=$code url=$url"
    failed=1
  fi
done

if ((failed != 0)); then
  echo "::error::Deployment verification failed for one or more services in $environment." >&2
  exit 1
fi

release_id="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["release_id"])' "$manifest_file")"
echo "Deployment verification passed for release ${release_id} in ${environment}."
