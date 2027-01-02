#!/usr/bin/env bash
# Runs infrastructure/realm/reconcile.py against the real Identity image: a new realm, a repeated run, and a realm
# with missing or changed settings, as after a restore.
set -euo pipefail
export MSYS_NO_PATHCONV=1
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && { pwd -W 2>/dev/null || pwd; })"
NAME="hm-realm-$$"
BASE=http://identity:8080/auth
PYTHON="$(sed -nE 's/.*"(docker\.io\/library\/python@sha256:[a-f0-9]{64})".*/\1/p' "$ROOT/infrastructure/terraform/stacks/clean-platform/database.tf")"
trap 'docker rm -f "$NAME-db" "$NAME" >/dev/null 2>&1 || :; docker network rm "$NAME" >/dev/null 2>&1 || :; docker rmi -f "$NAME" >/dev/null 2>&1 || :' EXIT
pass() { echo "PASS: $1"; }
fail() { echo "FAIL: $1"; docker logs --tail 20 "$NAME" 2>&1 || :; exit 1; }

docker build -q -t "$NAME" "$ROOT/services/identity-service" >/dev/null
docker network create "$NAME" >/dev/null
docker run -d --name "$NAME-db" --network "$NAME" --tmpfs /var/lib/postgresql/data -e POSTGRES_USER=keycloak -e POSTGRES_PASSWORD=local postgres:16.4-alpine >/dev/null
database=(-e "KC_DB_URL=jdbc:postgresql://$NAME-db:5432/keycloak" -e KC_DB_USERNAME=keycloak -e KC_DB_PASSWORD=local -e "KC_HOSTNAME=$BASE")
for _ in $(seq 1 60); do if docker exec "$NAME-db" pg_isready -q -h 127.0.0.1 -U keycloak; then break; fi; sleep 1; done
docker run -d --name "$NAME" --network "$NAME" --network-alias identity "${database[@]}" "$NAME" start --optimized --import-realm >/dev/null

# The same two containers as the ECS task.
command="$(sed -nE 's/^ *command *= *\[("bootstrap-admin".*)\]$/\1/p' "$ROOT/infrastructure/terraform/stacks/clean-platform/realm.tf" | tr -d '",')"
[[ -n "$command" ]] || fail "realm.tf has no bootstrap command"
reconcile() {
  # shellcheck disable=SC2086
  docker run --rm --network "$NAME" "${database[@]}" -e ADMIN_SECRET=only-for-this-test "$NAME" $command >/dev/null || return 1
  docker run --rm --network "$NAME" -e "BASE_URL=$BASE" -e "ENVIRONMENT=$1" -e ADMIN_SECRET=only-for-this-test ${SERVICE_SECRET:+-e "ORGANIZATION_CLIENT_SECRET=$SERVICE_SECRET"} ${METRICS_SECRET:+-e "METRICS_CLIENT_SECRET=$METRICS_SECRET"} \
    -e "REALM=$(gzip -c "$ROOT/services/identity-service/realm/huellamap-realm.json" | base64 -w0)" \
    -v "$ROOT/infrastructure/realm/reconcile.py:/reconcile.py:ro" "$PYTHON" python /reconcile.py
}
for _ in $(seq 1 120); do
  if docker run --rm --network "$NAME" "$PYTHON" python -c "import urllib.request; urllib.request.urlopen('$BASE/realms/huellamap', timeout=3)" >/dev/null 2>&1; then break; fi
  sleep 2
done
kcadm() { docker exec "$NAME" /opt/keycloak/bin/kcadm.sh "$@" --config /tmp/kcadm; }

output="$(reconcile prod)" || fail "new realm: $output"
echo "$output"
kcadm config credentials --server http://localhost:8080/auth --realm master --user huellamap-admin --password only-for-this-test >/dev/null 2>&1 || fail "the permanent administrator cannot sign in"
[[ "$(kcadm get clients -r master -q clientId=huellamap-realm-bootstrap --fields id --format csv)" == "" ]] || fail "the temporary administrator still exists"
web="$(kcadm get clients -r huellamap -q clientId=huellamap-web --fields id,redirectUris,webOrigins)"
grep -q 'https://identity:8080/oidc/callback' <<<"$web" || fail "web address: $web"
if grep -qE 'localhost|dynv6' <<<"$web"; then fail "PROD accepts other addresses: $web"; fi
pass "a new realm gets its address and one permanent administrator"

output="$(reconcile prod)" || fail "repeated run: $output"
grep -q 'Realm ready; 0 changes' <<<"$output" || fail "a repeated run made changes: $output"
pass "a repeated run changes nothing"

user="$(kcadm create users -r huellamap -s username=kept -s enabled=true -i 2>/dev/null)"
id="$(sed -nE 's/.*"id" : "([^"]+)".*/\1/p' <<<"$web")"
kcadm update realms/huellamap -s accessTokenLifespan=3600 -s registrationAllowed=false
kcadm update "clients/$id" -r huellamap -s 'redirectUris=["https://evil.example/*"]' -s directAccessGrantsEnabled=true
scope="$(kcadm get client-scopes -r huellamap --fields id,name --format csv --noquotes | sed -nE 's/^([^,]+),search-service-audience$/\1/p')"
kcadm delete "client-scopes/$scope" -r huellamap
output="$(reconcile qa)" || fail "changed realm: $output"
echo "$output"
web="$(kcadm get "clients/$id" -r huellamap)"
if grep -qE 'evil' <<<"$web" || ! grep -q '"directAccessGrantsEnabled" : false' <<<"$web" || ! grep -q 'localhost:5173' <<<"$web"; then fail "client not repaired"; fi
grep -q 'search-service-audience' <<<"$(kcadm get "clients/$id/optional-client-scopes" -r huellamap)" || fail "scope not repaired"
grep -q '"accessTokenLifespan" : 300' <<<"$(kcadm get realms/huellamap)" || fail "policy not repaired"
kcadm get "users/$user" -r huellamap >/dev/null || fail "a user was lost"
pass "a changed realm is repaired and its users are kept"

# Service account of Organization: disabled without its secret, and with only its own role.
service="$(kcadm get clients -r huellamap -q clientId=organization-service --fields id,enabled)"
grep -q '"enabled" : false' <<<"$service" || fail "the service account must be disabled without its secret: $service"
SERVICE_SECRET=only-for-this-test-service
output="$(reconcile qa)" || fail "service account: $output"
if grep -q "$SERVICE_SECRET" <<<"$output"; then fail "the secret was printed"; fi
output="$(reconcile qa)" && grep -q 'Realm ready; 0 changes' <<<"$output" || fail "repeated service account: $output"
claims="$(docker run --rm --network "$NAME" -e "BASE=$BASE" -e "SECRET=$SERVICE_SECRET" "$PYTHON" python -c "
import base64, json, os, urllib.parse, urllib.request
form = urllib.parse.urlencode({'grant_type': 'client_credentials', 'client_id': 'organization-service', 'client_secret': os.environ['SECRET']}).encode()
token = json.load(urllib.request.urlopen(os.environ['BASE'] + '/realms/huellamap/protocol/openid-connect/token', form))['access_token']
body = token.split('.')[1]
claims = json.loads(base64.urlsafe_b64decode(body + '=' * (-len(body) % 4)))
print(claims['aud'], sorted(set(claims['realm_access']['roles']) & {'ADMIN', 'ORGANIZATION', 'ORGANIZATION_SERVICE'}))")" || fail "service token"
[[ "$claims" == *reports-service* && "$claims" == *"['ORGANIZATION_SERVICE']" ]] || fail "service token: $claims"
pass "the service account of Organization needs its secret and only has its role"

# Service account of Prometheus: its token never has USER, which Keycloak gives to every account.
metrics="$(kcadm get clients -r huellamap -q clientId=observability --fields id,enabled)"
grep -q '"enabled" : false' <<<"$metrics" || fail "the metrics account must be disabled without its secret: $metrics"
METRICS_SECRET=only-for-this-test-metrics
output="$(reconcile qa)" || fail "metrics account: $output"
if grep -q "$METRICS_SECRET" <<<"$output"; then fail "the secret was printed"; fi
output="$(reconcile qa)" && grep -q 'Realm ready; 0 changes' <<<"$output" || fail "repeated metrics account: $output"
id="$(sed -nE 's/.*"id" : "([^"]+)".*/\1/p' <<<"$metrics")"
kcadm create "clients/$id/scope-mappings/realm" -r huellamap -b "[$(kcadm get roles/ADMIN -r huellamap)]" >/dev/null || fail "test setup"
output="$(reconcile qa)" && grep -q 'remove roles from its token' <<<"$output" || fail "an extra role was not removed: $output"
claims="$(docker run --rm --network "$NAME" -e "BASE=$BASE" -e "SECRET=$METRICS_SECRET" "$PYTHON" python -c "
import base64, json, os, urllib.parse, urllib.request
form = urllib.parse.urlencode({'grant_type': 'client_credentials', 'client_id': 'observability', 'client_secret': os.environ['SECRET']}).encode()
token = json.load(urllib.request.urlopen(os.environ['BASE'] + '/realms/huellamap/protocol/openid-connect/token', form))['access_token']
body = token.split('.')[1]
claims = json.loads(base64.urlsafe_b64decode(body + '=' * (-len(body) % 4)))
print(sorted(claims['aud']), claims['realm_access']['roles'])")" || fail "metrics token"
[[ "$claims" == "['analytics-service', 'organization-service', 'reports-service', 'search-service'] ['METRICS_READER']" ]] || fail "metrics token: $claims"
pass "the account of Prometheus needs its secret and its token only has its role"
unset SERVICE_SECRET

# The role of the dedicated E2E account: the same task with another text in its second container.
grant() {
  # shellcheck disable=SC2086
  docker run --rm --network "$NAME" "${database[@]}" -e ADMIN_SECRET=only-for-this-test "$NAME" $command >/dev/null 2>&1 || :
  docker run --rm --network "$NAME" -e "BASE_URL=$BASE" -e "ENVIRONMENT=$1" -e ADMIN_SECRET=only-for-this-test \
    "$PYTHON" python -c "$(cat "$ROOT/infrastructure/realm/grant-e2e-organization.py")" 2>&1
}
roles() { kcadm get-roles -r huellamap --uusername "$1" --fields name --format csv --noquotes | sort | paste -sd, -; }
no_temporary() { [[ "$(kcadm get clients -r master -q clientId=huellamap-realm-bootstrap --fields id --format csv)" == "" ]] || fail "$1: the temporary administrator still exists"; }
if output="$(grant qa)" || ! grep -q 'does not exist' <<<"$output"; then fail "missing account: $output"; fi
no_temporary "missing account"
account=hm57-e2e-org-9d7cfd
kcadm create users -r huellamap -s "username=$account" -s enabled=true 2>/dev/null
others="$(roles kept)"
if output="$(grant prod)" || ! grep -q 'only exists for QA' <<<"$output"; then fail "PROD: $output"; fi
no_temporary PROD
[[ "$(roles "$account")" != *ORGANIZATION* ]] || fail "PROD assigned the role"
output="$(grant qa)" || fail "role: $output"
echo "$output"
no_temporary role
[[ "$(roles "$account")" == *ORGANIZATION* && "$(roles "$account")" != *ADMIN* && "$(roles kept)" == "$others" ]] || fail "wrong roles"
output="$(grant qa)" && grep -q 'already assigned' <<<"$output" || fail "repeated role: $output"

# Interrupted before the second container could delete the administrator. Both the next run and the normal task do it.
interrupted() {
  # shellcheck disable=SC2086
  docker run --rm --network "$NAME" "${database[@]}" -e ADMIN_SECRET=only-for-this-test "$NAME" $command >/dev/null 2>&1
  [[ "$(kcadm get clients -r master -q clientId=huellamap-realm-bootstrap --fields id --format csv)" != "" ]] || fail "the interruption was not simulated"
}
interrupted; output="$(grant qa)" || fail "after an interruption: $output"
no_temporary "repeated after an interruption"
interrupted; output="$(docker run --rm --network "$NAME" -e "BASE_URL=$BASE" -e ENVIRONMENT=qa -e ADMIN_SECRET=only-for-this-test \
  -e "REALM=$(gzip -c "$ROOT/services/identity-service/realm/huellamap-realm.json" | base64 -w0)" \
  -v "$ROOT/infrastructure/realm/reconcile.py:/reconcile.py:ro" "$PYTHON" python /reconcile.py 2>&1)" || fail "normal task: $output"
no_temporary "normal task after an interruption"
[[ "$(roles "$account")" == *ORGANIZATION* && "$(roles kept)" == "$others" ]] || fail "the interruption changed roles"
pass "an interrupted run leaves no temporary administrator after the next task"

kcadm add-roles -r huellamap --uusername "$account" --rolename ADMIN
if output="$(grant qa)" || ! grep -q 'other roles' <<<"$output"; then fail "account with more roles: $output"; fi
no_temporary "account with more roles"
pass "only the dedicated E2E account of QA gets ORGANIZATION, and the temporary administrator is always deleted"
