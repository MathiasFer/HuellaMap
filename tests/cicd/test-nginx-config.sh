#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
CONFIG="$REPO_ROOT/infrastructure/terraform/modules/compute/templates/huellamap-nginx.conf"

fail() {
  echo "FAIL: $1" >&2
  exit 1
}

grep -Fq 'absolute_redirect off;' "$CONFIG" ||
  fail "Nginx-generated redirects must remain relative"
grep -Fq 'return 301 /auth/;' "$CONFIG" ||
  fail "the /auth redirect must preserve the caller's host and scheme"
[[ "$(grep -Fc 'if ($forwarded_proto != https) { return 403; }' "$CONFIG")" -eq 5 ]] ||
  fail "all public authentication and Reports routes must reject non-HTTPS origins"
grep -Fq 'proxy_pass http://127.0.0.1:8081;' "$CONFIG" ||
  fail "Keycloak must remain loopback-bound"
grep -Fq 'proxy_pass http://127.0.0.1:8082;' "$CONFIG" ||
  fail "Reports Service must remain loopback-bound"

internal="$(awk '/location \^~ \/api\/reports\/organization-reports \{/ { capture=1 } capture { print } capture && /^    }/ { exit }' "$CONFIG")"
grep -Fxq '        return 404;' <<< "$internal" ||
  fail "the internal organization reports operation must not be public"
! grep -Fq 'proxy_pass' <<< "$internal" ||
  fail "the internal organization reports operation must not reach Reports"

geocoding="$(awk '/location \/api\/geocoding\// { capture=1 } capture { print } capture && /^    }/ { exit }' "$CONFIG")"
grep -Fq 'proxy_pass http://127.0.0.1:8082;' <<< "$geocoding" ||
  fail "geocoding must route to Reports rather than the SPA"
grep -Fq 'if ($forwarded_proto != https) { return 403; }' <<< "$geocoding" ||
  fail "geocoding must retain the origin TLS guard"

python3 - "$REPO_ROOT" <<'PYTEST'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
profile = json.loads((root / "infrastructure/terraform/environments/qa/university-origin.staged.json").read_text())
realm = json.loads((root / "services/identity-service/realm/huellamap-realm.json").read_text())
clients = {client["clientId"]: client for client in realm["clients"]}
origin = "https://matiasfernandezqa1.distribuidauce.org"
issuer = origin + "/auth/realms/" + realm["realm"]
assert profile["environment"] == "qa" and profile["status"] == "staged"
assert profile["requiresVerifiedOriginTls"] is True
assert profile["academicDemo"] == {"allowHttpOriginForAuthentication": False, "productionAllowed": False}
assert profile["publicOrigin"] == origin
assert profile["identity"]["KC_HOSTNAME"] == origin + "/auth"
assert profile["identity"]["KC_HOSTNAME_STRICT"] is True
assert profile["reports"]["OIDC_ISSUER_URI"] == issuer == profile["frontend"]["VITE_OIDC_AUTHORITY"]
assert profile["reports"]["OIDC_JWKS_URI"] == issuer + "/protocol/openid-connect/certs"
assert profile["reports"]["OIDC_AUDIENCE"] == "reports-service"
assert profile["webClient"] == {"addRedirectUris": [origin + "/oidc/callback"],
                                "addWebOrigins": [origin],
                                "addPostLogoutRedirectUris": [origin + "/"]}
for name, urls in profile["nativeClients"].items():
    assert clients[name]["redirectUris"] == [urls["callback"]]
    assert clients[name]["attributes"]["post.logout.redirect.uris"] == urls["logout"]
for name in (*profile["nativeClients"], profile["frontend"]["VITE_OIDC_CLIENT_ID"]):
    assert clients[name]["attributes"]["pkce.code.challenge.method"] == "S256"
PYTEST

echo "Nginx relative redirects, internal operation, geocoding routing, and insecure-origin guards passed."
