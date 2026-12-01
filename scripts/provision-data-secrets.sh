#!/usr/bin/env bash
set -euo pipefail

# Provision SSM SecureString parameters for HuellaMap persistent data infrastructure.
# Usage: ./scripts/provision-data-secrets.sh [qa|prod] [aws-profile]

ENVIRONMENT="${1:-qa}"
AWS_PROFILE="${2:-}"

if [[ "$ENVIRONMENT" != "qa" && "$ENVIRONMENT" != "prod" ]]; then
    echo "Usage: $0 [qa|prod] [aws-profile]" >&2
    exit 1
fi

PREFIX="/huellamap/$ENVIRONMENT/data"
AWS_CMD=(aws ssm)
if [[ -n "$AWS_PROFILE" ]]; then
    AWS_CMD+=(--profile "$AWS_PROFILE")
fi
case "$ENVIRONMENT" in
    qa) EXPECTED_ACCOUNT="485209667102" ;;
    prod) EXPECTED_ACCOUNT="911352156609" ;;
esac
AWS_STS=(aws sts)
if [[ -n "$AWS_PROFILE" ]]; then AWS_STS+=(--profile "$AWS_PROFILE"); fi
ACTUAL_ACCOUNT="$("${AWS_STS[@]}" get-caller-identity --query Account --output text)"
if [[ "$ACTUAL_ACCOUNT" != "$EXPECTED_ACCOUNT" ]]; then
    echo "ERROR: Account guard failed: expected $EXPECTED_ACCOUNT for $ENVIRONMENT, got $ACTUAL_ACCOUNT." >&2
    exit 1
fi

generate_password() {
    # Generate 32-character alphanumeric password
    LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 32 || true
}

SECRETS=(
    "postgres/admin-password:PostgreSQL superuser password"
    "postgres/keycloak-password:PostgreSQL Keycloak role password"
    "postgres/reports-password:PostgreSQL Reports role password"
    "elasticsearch/password:Elasticsearch elastic superuser password"
    "elasticsearch/search-password:Restricted Elasticsearch user password for Search Service"
)

echo "======================================================================"
echo "HuellaMap Data Secrets Provisioning (Bash)"
echo "Environment: $ENVIRONMENT | Prefix: $PREFIX"
echo "======================================================================"

for item in "${SECRETS[@]}"; do
    KEY="${item%%:*}"
    DESC="${item#*:}"
    PARAM_NAME="$PREFIX/$KEY"

    echo "Checking parameter: $PARAM_NAME ($DESC)..."
    if "${AWS_CMD[@]}" get-parameter --name "$PARAM_NAME" >/dev/null 2>&1; then
        echo "  Parameter already exists. Skipping (delete in SSM console or via CLI to regenerate)."
        continue
    fi

    PASSWORD="$(generate_password)"
    echo "  Writing new SecureString parameter..."

    "${AWS_CMD[@]}" put-parameter \
        --name "$PARAM_NAME" \
        --description "$DESC" \
        --type "SecureString" \
        --value "$PASSWORD" \
        --tags "Key=Project,Value=huellamap" "Key=Environment,Value=$ENVIRONMENT" "Key=Tier,Value=data" "Key=Ticket,Value=HM-21" >/dev/null

    echo "  [OK] Successfully stored $PARAM_NAME"
done

echo "Secret provisioning completed."
