#!/usr/bin/env bash
set -euo pipefail

# Non-destructive SSM verification of the data host and running application hosts.
# Usage: ./scripts/verify-data-services.sh [qa|prod] [aws-profile] [data-instance-id]
# HM21_*_TIMEOUT_SECONDS and HM21_POLL_INTERVAL_SECONDS configure bounded waits.

ENVIRONMENT="${1:-qa}"
AWS_PROFILE="${2:-}"
INSTANCE_ID="${3:-}"
SSM_WAIT_TIMEOUT_SECONDS="${HM21_SSM_WAIT_TIMEOUT_SECONDS:-1200}"
STORAGE_WAIT_TIMEOUT_SECONDS="${HM21_STORAGE_WAIT_TIMEOUT_SECONDS:-180}"
SERVICE_WAIT_TIMEOUT_SECONDS="${HM21_SERVICE_WAIT_TIMEOUT_SECONDS:-600}"
POLL_INTERVAL_SECONDS="${HM21_POLL_INTERVAL_SECONDS:-5}"
REGION="us-east-1"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REMOTE_SCRIPT="$SCRIPT_DIR/verify-data-services-remote.sh"

if [[ "$ENVIRONMENT" != "qa" && "$ENVIRONMENT" != "prod" ]]; then
    echo "ERROR: Environment must be qa or prod." >&2
    exit 2
fi
for timeout in "$SSM_WAIT_TIMEOUT_SECONDS" "$STORAGE_WAIT_TIMEOUT_SECONDS" "$SERVICE_WAIT_TIMEOUT_SECONDS" "$POLL_INTERVAL_SECONDS"; do
    if [[ ! "$timeout" =~ ^[1-9][0-9]*$ ]]; then
        echo "ERROR: All timeouts and poll interval must be positive integers." >&2
        exit 2
    fi
done
if [[ ! -f "$REMOTE_SCRIPT" ]]; then
    echo "ERROR: Remote verifier not found: $REMOTE_SCRIPT" >&2
    exit 1
fi

AWS_CMD=(aws --region "$REGION")
if [[ -n "$AWS_PROFILE" ]]; then
    AWS_CMD+=(--profile "$AWS_PROFILE")
fi

case "$ENVIRONMENT" in
    qa) EXPECTED_ACCOUNT="485209667102" ;;
    prod) EXPECTED_ACCOUNT="911352156609" ;;
esac
ACTUAL_ACCOUNT="$("${AWS_CMD[@]}" sts get-caller-identity --query Account --output text)"
if [[ "$ACTUAL_ACCOUNT" != "$EXPECTED_ACCOUNT" ]]; then
    echo "ERROR: Account guard failed: expected $EXPECTED_ACCOUNT for $ENVIRONMENT, got $ACTUAL_ACCOUNT." >&2
    exit 1
fi

if [[ -z "$INSTANCE_ID" ]]; then
    INSTANCE_ID="$("${AWS_CMD[@]}" ec2 describe-instances \
        --filters "Name=tag:Name,Values=huellamap-$ENVIRONMENT-data" "Name=instance-state-name,Values=running" \
        --query "Reservations[0].Instances[0].InstanceId" --output text)"
fi
if [[ -z "$INSTANCE_ID" || "$INSTANCE_ID" == "None" ]]; then
    echo "ERROR: Could not resolve a running data instance for $ENVIRONMENT." >&2
    exit 1
fi
INSTANCE_STATE="$("${AWS_CMD[@]}" ec2 describe-instances --instance-ids "$INSTANCE_ID" \
    --query "Reservations[0].Instances[0].State.Name" --output text)"
INSTANCE_NAME="$("${AWS_CMD[@]}" ec2 describe-instances --instance-ids "$INSTANCE_ID" \
    --query "Reservations[0].Instances[0].Tags[?Key=='Name'].Value | [0]" --output text)"
if [[ "$INSTANCE_STATE" != "running" || "$INSTANCE_NAME" != "huellamap-$ENVIRONMENT-data" ]]; then
    echo "ERROR: Target $INSTANCE_ID is not the running $ENVIRONMENT data instance." >&2
    exit 1
fi

wait_for_ssm() {
    local target="$1"
    local deadline=$(( $(date +%s) + SSM_WAIT_TIMEOUT_SECONDS ))
    local started_at
    local next_progress
    local now
    local status
    started_at="$(date +%s)"
    next_progress=$(( started_at + 10 ))
    while (( $(date +%s) < deadline )); do
        status="$("${AWS_CMD[@]}" ssm describe-instance-information \
            --filters "Key=InstanceIds,Values=$target" \
            --query "InstanceInformationList[0].PingStatus" --output text 2>/dev/null || true)"
        if [[ "$status" == "Online" ]]; then
            return 0
        fi
        now="$(date +%s)"
        if (( now >= next_progress )); then
            echo "[ssm] waiting for $target: ping=$status elapsed=$(( now - started_at ))s"
            next_progress=$(( now + 10 ))
        fi
        local remaining=$(( next_progress - now ))
        local delay="$POLL_INTERVAL_SECONDS"
        if (( remaining > 0 && remaining < delay )); then delay="$remaining"; fi
        sleep "$delay"
    done
    echo "ERROR: SSM instance $target did not become Online within ${SSM_WAIT_TIMEOUT_SECONDS}s." >&2
    "${AWS_CMD[@]}" ssm describe-instance-information --filters "Key=InstanceIds,Values=$target" \
        --output json >&2 || true
    return 1
}

invoke_remote() {
    local target="$1"
    local mode="$2"
    shift 2
    local arguments="$*"
    local compressed
    local command
    local request_file
    local command_id
    local status="Pending"
    local deadline
    local started_at
    local next_progress
    local now
    local response

    compressed="$(gzip -c "$REMOTE_SCRIPT" | base64 | tr -d '\r\n')"
    command="printf '%s' '$compressed' | base64 -d | gzip -dc | bash -s -- $mode $ENVIRONMENT $arguments"
    request_file="$(mktemp)"
    local command_timeout=$(( SERVICE_WAIT_TIMEOUT_SECONDS + STORAGE_WAIT_TIMEOUT_SECONDS + 180 ))
    if (( command_timeout > 3600 )); then command_timeout=3600; fi
    printf '{"DocumentName":"AWS-RunShellScript","InstanceIds":["%s"],"Parameters":{"commands":["%s"]},"TimeoutSeconds":%d}' \
        "$target" "$command" "$command_timeout" > "$request_file"

    if ! command_id="$("${AWS_CMD[@]}" ssm send-command --cli-input-json "file://$request_file" \
        --query "Command.CommandId" --output text)"; then
        rm -f "$request_file"
        echo "ERROR: Failed to send SSM command to $target." >&2
        return 1
    fi
    rm -f "$request_file"
    echo "SSM command $command_id sent to $target."

    started_at="$(date +%s)"
    next_progress=$(( started_at + 10 ))
    deadline=$(( $(date +%s) + SSM_WAIT_TIMEOUT_SECONDS ))
    while (( $(date +%s) < deadline )); do
        status="$("${AWS_CMD[@]}" ssm get-command-invocation --command-id "$command_id" \
            --instance-id "$target" --query "Status" --output text 2>/dev/null || echo Pending)"
        case "$status" in
            Success|Failed|TimedOut|Cancelled|DeliveryTimedOut|ExecutionTimedOut|Undeliverable|Terminated) break ;;
        esac
        now="$(date +%s)"
        if (( now >= next_progress )); then
            echo "[ssm] command $command_id: status=$status elapsed=$(( now - started_at ))s"
            next_progress=$(( now + 10 ))
        fi
        local remaining=$(( next_progress - now ))
        local delay="$POLL_INTERVAL_SECONDS"
        if (( remaining > 0 && remaining < delay )); then delay="$remaining"; fi
        sleep "$delay"
    done
    case "$status" in
        Success|Failed|TimedOut|Cancelled|DeliveryTimedOut|ExecutionTimedOut|Undeliverable|Terminated) ;;
        *)
            echo "ERROR: SSM command $command_id exceeded ${SSM_WAIT_TIMEOUT_SECONDS}s; status=$status elapsed=$(( $(date +%s) - started_at ))s." >&2
            "${AWS_CMD[@]}" ssm get-command-invocation --command-id "$command_id" --instance-id "$target" \
                --query '{Status:Status,StatusDetails:StatusDetails,ResponseCode:ResponseCode,StandardOutputContent:StandardOutputContent,StandardErrorContent:StandardErrorContent}' \
                --output json >&2 || true
            return 124
            ;;
    esac

    if [[ "$status" != "Success" ]]; then
        "${AWS_CMD[@]}" ssm get-command-invocation --command-id "$command_id" --instance-id "$target" \
            --query '{Status:Status,StatusDetails:StatusDetails,ResponseCode:ResponseCode,StandardOutputContent:StandardOutputContent,StandardErrorContent:StandardErrorContent}' \
            --output json >&2 || true
        echo "ERROR: Verification command ended with status $status after $(( $(date +%s) - started_at ))s." >&2
        return 1
    fi
    response="$("${AWS_CMD[@]}" ssm get-command-invocation --command-id "$command_id" --instance-id "$target" \
        --query "StandardOutputContent" --output text)"
    if [[ -n "$response" && "$response" != "None" ]]; then printf '%s\n' "$response"; fi
}

echo "Waiting for data instance $INSTANCE_ID to become SSM Online..."
wait_for_ssm "$INSTANCE_ID"
invoke_remote "$INSTANCE_ID" data "$STORAGE_WAIT_TIMEOUT_SECONDS" "$SERVICE_WAIT_TIMEOUT_SECONDS" "$POLL_INTERVAL_SECONDS"

PRIVATE_IP="$("${AWS_CMD[@]}" ec2 describe-instances --instance-ids "$INSTANCE_ID" \
    --query "Reservations[0].Instances[0].PrivateIpAddress" --output text)"
APP_IDS="$("${AWS_CMD[@]}" ec2 describe-instances \
    --filters "Name=tag:Name,Values=huellamap-$ENVIRONMENT-app" "Name=instance-state-name,Values=running" \
    --query "Reservations[*].Instances[*].InstanceId" --output text)"
if [[ -z "$PRIVATE_IP" || "$PRIVATE_IP" == "None" || -z "$APP_IDS" || "$APP_IDS" == "None" ]]; then
    echo "ERROR: Could not resolve the data private IP or running application instances." >&2
    exit 1
fi

for app_id in $APP_IDS; do
    echo "Waiting for application instance $app_id to become SSM Online..."
    wait_for_ssm "$app_id"
    invoke_remote "$app_id" app "$PRIVATE_IP"
done
