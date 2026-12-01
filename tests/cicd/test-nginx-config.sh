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
[[ "$(grep -Fc 'if ($forwarded_proto != https) { return 403; }' "$CONFIG")" -eq 4 ]] ||
  fail "all public authentication and Reports routes must reject non-HTTPS origins"
grep -Fq 'proxy_pass http://127.0.0.1:8081;' "$CONFIG" ||
  fail "Keycloak must remain loopback-bound"
grep -Fq 'proxy_pass http://127.0.0.1:8082;' "$CONFIG" ||
  fail "Reports Service must remain loopback-bound"

echo "Nginx relative-redirect and insecure-origin guards passed."
