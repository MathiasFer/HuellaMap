#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
WORKFLOW="$REPO_ROOT/.github/workflows/reusable-deploy.yml"
HELPER="$REPO_ROOT/scripts/lib/ssm-connectivity.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

mkdir -p "$tmp/bin"
cat >"$tmp/bin/aws" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail

args="$*"
[[ "$args" == *"ssm describe-instance-information"* ]] || exit 2
[[ "$args" == *"--region us-east-1"* ]] || exit 2
[[ "$args" == *"--filters Key=InstanceIds,Values=i-test-1234567890abcdef0"* ]] || exit 2
[[ "$args" == *"--query InstanceInformationList[0].PingStatus"* ]] || exit 2
[[ "$args" == *"--output text"* ]] || exit 2
[[ "$args" != *"--instance-ids"* ]] || exit 2

count=0
[[ ! -f "$SSM_TEST_CALLS" ]] || count="$(<"$SSM_TEST_CALLS")"
count=$((count + 1))
printf '%s\n' "$count" >"$SSM_TEST_CALLS"
if ((count == 1)); then
  printf 'ConnectionLost\n'
else
  printf 'Online\n'
fi
STUB
cat >"$tmp/bin/sleep" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$1" >>"$SSM_TEST_SLEEPS"
STUB
chmod +x "$tmp/bin/aws" "$tmp/bin/sleep"

export PATH="$tmp/bin:$PATH"
export AWS_REGION=us-east-1
export SSM_TEST_CALLS="$tmp/calls"
export SSM_TEST_SLEEPS="$tmp/sleeps"

# shellcheck source=../../scripts/lib/ssm-connectivity.sh
source "$HELPER"
if ! wait_for_ssm_online i-test-1234567890abcdef0; then
  echo "FAIL: SSM connectivity polling did not accept Online."
  exit 1
fi

calls="$(<"$SSM_TEST_CALLS")"
sleeps="$(<"$SSM_TEST_SLEEPS")"
[[ "$calls" == "2" ]] || { echo "FAIL: expected a retry before Online; got $calls calls."; exit 1; }
[[ "$sleeps" == "15" ]] || { echo "FAIL: expected one 15-second polling delay."; exit 1; }
grep -Fq 'source scripts/lib/ssm-connectivity.sh' "$WORKFLOW"
grep -Fq 'wait_for_ssm_online "$instance_id"' "$WORKFLOW"

echo "PASS: SSM polling uses the instance-ID filter, configured region, exact status query, and retries."
