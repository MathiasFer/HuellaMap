wait_for_ssm_online() {
  local instance_id="${1:?instance ID is required}"
  local region="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"
  local ping_status

  echo "Waiting for SSM connectivity on $instance_id..."
  for ((attempt = 1; attempt <= 40; attempt++)); do
    if ping_status="$(aws ssm describe-instance-information \
      --region "$region" \
      --filters "Key=InstanceIds,Values=$instance_id" \
      --query 'InstanceInformationList[0].PingStatus' \
      --output text 2>/dev/null)"; then
      ping_status="${ping_status//$'\r'/}"
      ping_status="${ping_status//$'\n'/}"
      if [[ "$ping_status" == "Online" ]]; then
        return 0
      fi
    fi
    sleep 15
  done

  echo "::error::Instance $instance_id never became SSM Online within 10 minutes."
  return 1
}
