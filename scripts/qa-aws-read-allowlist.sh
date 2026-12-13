#!/usr/bin/env bash
# QA-only AWS Academy exception (owner decision, HM-37/HM-38): Academy denies sts:AssumeRole, so
# the Reports validation uses the existing temporary QA credentials. This wrapper is installed as
# `aws` on PATH for the verification steps only and lets through exactly the read calls the
# verifier needs, in account 485209667102 and us-east-1. It is a command allowlist, NOT IAM-enforced
# read-only access: the credentials themselves can do more. Never use this for PROD.
set -euo pipefail
REAL_AWS="${QA_REAL_AWS:?QA_REAL_AWS must point to the real aws binary}"

args=("$@")
# The verifier always appends: --region us-east-1 --output json
n=${#args[@]}
(( n >= 6 )) && [[ "${args[n-4]} ${args[n-3]} ${args[n-2]} ${args[n-1]}" == "--region us-east-1 --output json" ]] \
  || { echo "aws allowlist: unexpected region or output" >&2; exit 97; }
command="${args[0]} ${args[1]}"
rest=("${args[@]:2:n-6}")
for a in "${rest[@]}"; do
  [[ "$a" == --profile* || "$a" == --endpoint-url* || "$a" == --cli-input* || "$a" == --with-decryption ]] \
    && { echo "aws allowlist: option not allowed" >&2; exit 97; }
done
case "$command" in
  "sts get-caller-identity" | \
  "ecs describe-services" | "ecs describe-task-definition" | "ecs list-tasks" | "ecs describe-tasks" | \
  "elbv2 describe-target-groups" | "elbv2 describe-target-health" | "elbv2 describe-listeners" | "elbv2 describe-rules" | \
  "apigatewayv2 get-apis" | "apigatewayv2 get-routes" | "apigatewayv2 get-integrations") ;;
  "ssm get-parameter")
    [[ "${rest[*]}" == "--name /huellamap/qa/compute/activation/reports-service" ]] \
      || { echo "aws allowlist: parameter not allowed" >&2; exit 97; } ;;
  *) echo "aws allowlist: command not allowed: $command" >&2; exit 97 ;;
esac
account=$("$REAL_AWS" sts get-caller-identity --region us-east-1 --query Account --output text)
[[ "$account" == 485209667102 ]] || { echo "aws allowlist: unexpected AWS account" >&2; exit 98; }
exec "$REAL_AWS" "$@"
