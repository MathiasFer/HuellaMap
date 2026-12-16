#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
SERVICE_DIR="$ROOT_DIR/services/identity-service"
COMPOSE_FILE="$SERVICE_DIR/compose.yaml"
ENV_FILE="${IDENTITY_ENV_FILE:-$SERVICE_DIR/.env}"
PROJECT_NAME="huellamap-identity-test-$(date +%s)-$$"
COMPOSE=(docker compose --project-name "$PROJECT_NAME" --env-file "$ENV_FILE" --file "$COMPOSE_FILE")
STATE_DIR="$(mktemp -d)"
STATE_FILE="$STATE_DIR/identity-state.json"
FRESH_STATE_FILE="$STATE_DIR/existing-user/identity-state.json"
mkdir "$STATE_DIR/existing-user"
IDENTITY_TEST_USERNAME="identity-test-$(date +%s)-$$"

if [[ ! -f "$ENV_FILE" ]]; then
    ENV_FILE="$SERVICE_DIR/.env.example"
    COMPOSE=(docker compose --project-name "$PROJECT_NAME" --env-file "$ENV_FILE" --file "$COMPOSE_FILE")
fi

set -a
# The checked-in example is shell-compatible and contains disposable values only.
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a
export IDENTITY_TEST_USERNAME
export IDENTITY_ISSUER="${IDENTITY_ISSUER:-http://127.0.0.1:${IDENTITY_HOST_PORT:-8080}/auth/realms/huellamap}"

cleanup() {
    "${COMPOSE[@]}" down --volumes --remove-orphans >/dev/null 2>&1 || true
    rm -f "$STATE_FILE" "$FRESH_STATE_FILE" "$STATE_DIR/candidate-compose.yaml"
    rmdir "$STATE_DIR/existing-user" "$STATE_DIR"
}
trap cleanup EXIT

if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
    echo "ERROR: Docker Engine and the Docker Compose plugin are required for Keycloak integration tests." >&2
    exit 1
fi
if ! command -v openssl >/dev/null 2>&1; then
    echo "ERROR: OpenSSL is required to verify JWT signatures." >&2
    exit 1
fi

python3 "$ROOT_DIR/tests/identity/test_realm_config.py"
build=--build
if [[ -n "${IDENTITY_TEST_IMAGE:-}" ]]; then
    [[ "$IDENTITY_TEST_IMAGE" =~ ^huellamap-candidate/identity-service:[a-f0-9]{40}$ ]]
    printf 'services:\n  identity-service:\n    image: %s\n' "$IDENTITY_TEST_IMAGE" > "$STATE_DIR/candidate-compose.yaml"
    COMPOSE+=(--file "$STATE_DIR/candidate-compose.yaml")
    build=--no-build
fi
"${COMPOSE[@]}" config --quiet
"${COMPOSE[@]}" up "$build" --detach

wait_for_realm() {
    local url="$1"
    local deadline=$(( $(date +%s) + 240 ))
    while (( $(date +%s) < deadline )); do
        if python3 -c 'import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=3).read()' "$url" >/dev/null 2>&1; then
            return 0
        fi
        sleep 3
    done
    echo "ERROR: Keycloak did not become ready at $url within 240 seconds." >&2
    "${COMPOSE[@]}" ps >&2 || true
    return 1
}

wait_for_registration_page() {
    local issuer="$1"
    local deadline=$(( $(date +%s) + 240 ))
    while (( $(date +%s) < deadline )); do
        if python3 -c '
import base64, hashlib, sys, urllib.parse, urllib.request
issuer = sys.argv[1].rstrip("/")
verifier = "A" * 43
challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
url = issuer + "/protocol/openid-connect/auth?" + urllib.parse.urlencode({
    "client_id": "huellamap-web",
    "redirect_uri": "http://localhost:5173/oidc/callback",
    "response_type": "code",
    "scope": "openid",
    "code_challenge": challenge,
    "code_challenge_method": "S256",
    "state": "readiness",
    "nonce": "readiness",
})
with urllib.request.urlopen(url, timeout=5) as response:
    page = response.read().decode("utf-8", errors="replace")
if "/login-actions/registration" not in page:
    raise SystemExit(1)
' "$issuer" >/dev/null 2>&1; then
            return 0
        fi
        sleep 3
    done
    echo "ERROR: Keycloak registration page did not become ready at $issuer within 240 seconds." >&2
    "${COMPOSE[@]}" ps >&2 || true
    "${COMPOSE[@]}" logs --tail 40 identity-service >&2 || true
    return 1
}

BASE_URL="http://127.0.0.1:${IDENTITY_HOST_PORT:-8080}/auth"
wait_for_realm "$BASE_URL/realms/master/.well-known/openid-configuration"
wait_for_realm "$IDENTITY_ISSUER/.well-known/openid-configuration"
wait_for_registration_page "$IDENTITY_ISSUER"

python3 "$ROOT_DIR/tests/identity/test_oidc_integration.py" \
    --mode register --state-file "$STATE_FILE"

"${COMPOSE[@]}" restart identity-service
wait_for_realm "$IDENTITY_ISSUER/.well-known/openid-configuration"
python3 "$ROOT_DIR/tests/identity/test_oidc_integration.py" \
    --mode persisted --state-file "$STATE_FILE"

# QA signs in with an existing account and has no registration state in its workspace.
python3 "$ROOT_DIR/tests/identity/test_oidc_integration.py" \
    --mode login --state-file "$FRESH_STATE_FILE"
test ! -e "$FRESH_STATE_FILE"

# Only the disposable realm in this integration project receives short lifetimes.
update_test_realm() {
    "${COMPOSE[@]}" exec -T identity-service sh -ec '
        cfg=$(mktemp)
        trap '\''rm -f "$cfg"'\'' EXIT
        k=/opt/keycloak/bin/kcadm.sh
        "$k" config credentials --config "$cfg" --server http://127.0.0.1:8080/auth --realm master \
            --user "$KC_BOOTSTRAP_ADMIN_USERNAME" --password "$KC_BOOTSTRAP_ADMIN_PASSWORD" >/dev/null 2>&1
        "$k" update realms/huellamap --config "$cfg" -s accessTokenLifespan=4 \
            -s "ssoSessionIdleTimeout=$1" -s "ssoSessionMaxLifespan=$2" >/dev/null
    ' -- "$1" "$2"
}

update_test_realm 60 15
python3 "$ROOT_DIR/tests/identity/test_oidc_integration.py" \
    --mode short-session --state-file "$FRESH_STATE_FILE"
update_test_realm 5 120
python3 "$ROOT_DIR/tests/identity/test_oidc_integration.py" \
    --mode idle-session --state-file "$FRESH_STATE_FILE"
