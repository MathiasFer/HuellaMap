#!/usr/bin/env bash
# HM-37 n8n deployment entry point.
#
# Orchestrates the private n8n deployment on the persistent data host over AWS
# Systems Manager Run Command. This is the interface HM-37 should call from CI:
#
#   scripts/deploy-n8n.sh --environment qa --mode all
#
# It is non-interactive and idempotent. The environment-specific, non-secret
# configuration lives in automation/n8n/environments/<environment>.env; secrets
# are read from SSM by the host-side script (scripts/n8n-remote.sh).
#
# Use --dry-run to validate configuration and print the resolved plan without
# AWS credentials (used by tests and local review).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

usage() {
  cat <<'USAGE'
Usage: deploy-n8n.sh --environment <qa|prod> [--mode <bootstrap|deploy|import|verify|all>]
                     [--instance-id <id>] [--config-file <path>]
                     [--workflow-file <path>] [--compose-file <path>]
                     [--wait-timeout <seconds>] [--dry-run]

Environment variables:
  AWS_REGION / AWS_DEFAULT_REGION   AWS region (default us-east-1)
  N8N_DEPLOY_TIMEOUT_SECONDS        SSM command timeout (default 1800)
USAGE
}

environment=""
mode="all"
instance_id=""
config_file=""
workflow_file="$REPO_ROOT/automation/n8n/huellamap-report-webhook.json"
compose_file="$REPO_ROOT/automation/n8n/compose.yaml"
remote_script="$SCRIPT_DIR/n8n-remote.sh"
dry_run=false
region="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"
wait_timeout="${N8N_DEPLOY_TIMEOUT_SECONDS:-1800}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --environment) environment="${2:-}"; shift 2 ;;
    --mode) mode="${2:-}"; shift 2 ;;
    --instance-id) instance_id="${2:-}"; shift 2 ;;
    --config-file) config_file="${2:-}"; shift 2 ;;
    --workflow-file) workflow_file="${2:-}"; shift 2 ;;
    --compose-file) compose_file="${2:-}"; shift 2 ;;
    --wait-timeout) wait_timeout="${2:-}"; shift 2 ;;
    --dry-run) dry_run=true; shift ;;
    -h | --help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

case "$environment" in
  qa | prod) ;;
  *) echo "ERROR: --environment must be qa or prod." >&2; exit 2 ;;
esac
case "$mode" in
  bootstrap | deploy | import | verify | all) ;;
  *) echo "ERROR: --mode must be bootstrap, deploy, import, verify or all." >&2; exit 2 ;;
esac
if ! [[ "$wait_timeout" =~ ^[1-9][0-9]{0,4}$ ]] || ((wait_timeout < 30 || wait_timeout > 3600)); then
  echo "ERROR: --wait-timeout must be an integer between 30 and 3600." >&2
  exit 2
fi

[[ -n "$config_file" ]] || config_file="$REPO_ROOT/automation/n8n/environments/$environment.env"
for file in "$config_file" "$workflow_file" "$compose_file" "$remote_script"; do
  [[ -f "$file" ]] || { echo "ERROR: required file not found: $file" >&2; exit 1; }
done

set -a
# shellcheck disable=SC1090
. "$config_file"
set +a

: "${N8N_ENVIRONMENT:=$environment}"
: "${N8N_SSM_PREFIX:=/huellamap/$environment/automation}"
: "${N8N_COMPOSE_DIR:=/opt/huellamap/n8n}"
: "${N8N_IMAGE:=n8nio/n8n:1.88.0}"
if [[ "$N8N_ENVIRONMENT" != "$environment" ]]; then
  echo "ERROR: $config_file declares N8N_ENVIRONMENT=$N8N_ENVIRONMENT but --environment is $environment." >&2
  exit 1
fi

case "$environment" in
  qa) expected_account_id="485209667102" ;;
  prod) expected_account_id="911352156609" ;;
esac

[[ "$N8N_SSM_PREFIX" == "/huellamap/$environment/automation" ]] || {
  echo "ERROR: automation SSM prefix does not match the deployment environment." >&2
  exit 1
}
[[ "$N8N_COMPOSE_DIR" =~ ^/opt/huellamap/[a-zA-Z0-9_-]+$ ]] || {
  echo "ERROR: invalid compose directory." >&2
  exit 1
}

if [[ "$dry_run" == true ]]; then
  if command -v node >/dev/null 2>&1; then
    node -e 'JSON.parse(require("fs").readFileSync(process.argv[1], "utf8"))' "$workflow_file" ||
      { echo "ERROR: workflow file is not valid JSON: $workflow_file" >&2; exit 1; }
  fi
  echo "DRY RUN: n8n deployment plan (no AWS calls)"
  echo "  environment      : $environment"
  echo "  account          : $expected_account_id"
  echo "  region           : $region"
  echo "  mode             : $mode"
  echo "  instance tag     : Name=huellamap-$environment-data"
  echo "  instance id      : ${instance_id:-<resolved by tag>}"
  echo "  config file      : $config_file"
  echo "  compose file     : $compose_file"
  echo "  compose dir      : $N8N_COMPOSE_DIR"
  echo "  image            : $N8N_IMAGE"
  echo "  SSM prefix       : $N8N_SSM_PREFIX"
  echo "  workflow file    : $workflow_file"
  exit 0
fi

if ! command -v aws >/dev/null 2>&1; then
  echo "ERROR: AWS CLI was not found in PATH." >&2
  exit 1
fi
if ! command -v gzip >/dev/null 2>&1 || ! command -v base64 >/dev/null 2>&1; then
  echo "ERROR: gzip and base64 are required." >&2
  exit 1
fi

# shellcheck source=lib/account-guard.sh
source "$SCRIPT_DIR/lib/account-guard.sh"
verify_aws_account "$expected_account_id" "$environment"

if [[ -z "$instance_id" ]]; then
  instance_id="$(aws ec2 describe-instances --region "$region" \
    --filters "Name=tag:Name,Values=huellamap-$environment-data" "Name=instance-state-name,Values=running" \
    --query 'Reservations[0].Instances[0].InstanceId' --output text)"
fi
instance_id="${instance_id//[[:space:]]/}"
if [[ -z "$instance_id" || "$instance_id" == "None" ]]; then
  echo "ERROR: Could not resolve a running huellamap-$environment-data instance." >&2
  exit 1
fi
instance_name="$(aws ec2 describe-instances --region "$region" --instance-ids "$instance_id" \
  --query 'Reservations[0].Instances[0].Tags[?Key==`Name`].Value | [0]' --output text)"
instance_state="$(aws ec2 describe-instances --region "$region" --instance-ids "$instance_id" \
  --query 'Reservations[0].Instances[0].State.Name' --output text)"
if [[ "$instance_name" != "huellamap-$environment-data" || "$instance_state" != "running" ]]; then
  echo "ERROR: $instance_id is not the running $environment data instance (name='$instance_name', state='$instance_state')." >&2
  exit 1
fi
echo "Target data instance: $instance_id ($instance_name)"

# shellcheck source=lib/ssm-connectivity.sh
source "$SCRIPT_DIR/lib/ssm-connectivity.sh"
wait_for_ssm_online "$instance_id"

remote_dir="$N8N_COMPOSE_DIR"
remote_config="$remote_dir/deploy.env"
remote_compose="$remote_dir/compose.yaml"
remote_workflow="$remote_dir/workflow.json"
remote_exec="$remote_dir/n8n-remote.sh"

payload_remote="$(gzip -c "$remote_script" | base64 | tr -d '\r\n')"
payload_config="$(base64 <"$config_file" | tr -d '\r\n')"
payload_compose="$(gzip -c "$compose_file" | base64 | tr -d '\r\n')"
payload_workflow="$(gzip -c "$workflow_file" | base64 | tr -d '\r\n')"

command="set -e
umask 077
exec 9>/run/lock/huellamap-n8n-$environment.lock
flock -w 15 9
if [ '$mode' = verify ]; then
  exec '$remote_exec' --environment '$environment' --mode verify --config-file '$remote_config'
fi
mkdir -p '$remote_dir'
printf '%s' '$payload_config' | base64 -d > '$remote_config'
printf '%s' '$payload_compose' | base64 -d | gzip -d > '$remote_compose'
printf '%s' '$payload_workflow' | base64 -d | gzip -d > '$remote_workflow'
printf '%s' '$payload_remote' | base64 -d | gzip -d > '$remote_exec'
chmod 600 '$remote_config' '$remote_compose' '$remote_workflow'
chmod 700 '$remote_exec'
'$remote_exec' --environment '$environment' --mode '$mode' --config-file '$remote_config' --workflow-file '$remote_workflow'"

extract_json_field() {
  local payload="$1" index="$2"
  if command -v jq >/dev/null 2>&1; then
    jq -r ".[$index]" <<<"$payload"
  else
    python3 -c 'import json,sys; print(json.loads(sys.argv[1])[int(sys.argv[2])])' "$payload" "$index"
  fi
}

if command -v jq >/dev/null 2>&1; then
  parameters="$(jq -n --arg c "$command" --arg timeout "$wait_timeout" '{commands: [$c], executionTimeout: [$timeout]}')"
elif command -v python3 >/dev/null 2>&1; then
  parameters="$(python3 -c 'import json,sys; print(json.dumps({"commands": [sys.argv[1]], "executionTimeout": [sys.argv[2]]}))' "$command" "$wait_timeout")"
else
  echo "ERROR: jq or python3 is required to build the SSM request." >&2
  exit 1
fi

command_id="$(aws ssm send-command --region "$region" \
  --document-name AWS-RunShellScript \
  --instance-ids "$instance_id" \
  --timeout "$wait_timeout" \
  --parameters "$parameters" \
  --query 'Command.CommandId' --output text)"
echo "SSM command $command_id sent to $instance_id (mode=$mode)."

status="Pending"
deadline=$(($(date +%s) + wait_timeout))
while :; do
  invocation="$(aws ssm get-command-invocation --region "$region" \
    --command-id "$command_id" --instance-id "$instance_id" \
    --query '[Status,StandardOutputContent,StandardErrorContent]' --output json 2>/dev/null \
    || echo '["Pending","",""]')"
  status="$(extract_json_field "$invocation" 0)"
  case "$status" in
    Success)
      extract_json_field "$invocation" 1
      echo "n8n $mode deployment succeeded on $instance_id."
      exit 0
      ;;
    Failed | Cancelled | TimedOut | DeliveryTimedOut | ExecutionTimedOut | Undeliverable | Terminated)
      echo "ERROR: SSM command ended with status $status on $instance_id." >&2
      extract_json_field "$invocation" 1 >&2
      extract_json_field "$invocation" 2 >&2
      exit 1
      ;;
  esac
  if (($(date +%s) >= deadline)); then
    aws ssm cancel-command --region "$region" --command-id "$command_id" --instance-ids "$instance_id" >/dev/null 2>&1 || true
    echo "ERROR: SSM command $command_id did not finish within ${wait_timeout}s (last status: $status)." >&2
    exit 1
  fi
  sleep 15
done
