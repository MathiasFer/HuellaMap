"""Second container of the realm task. Makes the huellamap realm equal to the versioned definition.

The first container created a temporary administrator (a service account). This one uses it to apply the policy,
roles, scopes and clients of huellamap-realm.json, sets the web addresses of this environment, creates the
permanent administrator if it does not exist, and always deletes the temporary one. It works for a new realm and
for a restored one, never touches users or their passwords, and can be repeated.

  BASE_URL      https://<host>/auth
  ENVIRONMENT   qa or prod. Only QA accepts the local development addresses.
  REALM         huellamap-realm.json, gzip and base64
  ADMIN_SECRET  password of the administrators
  ORGANIZATION_CLIENT_SECRET, METRICS_CLIENT_SECRET  optional. Without its secret, the service account of Organization
                or of Prometheus stays disabled.
"""
import base64
import gzip
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

TEMPORARY = "huellamap-realm-bootstrap"
ADMINISTRATOR = "huellamap-admin"
# Service accounts: the variable with their secret, and the only role that they receive.
SERVICES = {"organization-service": ("ORGANIZATION_CLIENT_SECRET", "ORGANIZATION_SERVICE"),
            "observability": ("METRICS_CLIENT_SECRET", "METRICS_READER")}
LOCAL = ("http://localhost:", "http://127.0.0.1:")


class Keycloak:
    def __init__(self, base):
        self.base, self.token, self.changes = base, None, 0

    def call(self, method, path, body=None, form=None, missing=False):
        headers = {"Content-Type": "application/x-www-form-urlencoded" if form else "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = urllib.parse.urlencode(form).encode() if form else None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, data, headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read() or b"null")
        except urllib.error.HTTPError as error:
            if missing and error.code == 404:
                return None
            # The body may repeat what was sent, so only the status is reported.
            raise SystemExit(f"Keycloak {method} {path.split('?')[0]} failed with HTTP {error.code}") from None

    def change(self, text, method, path, body=None):
        self.call(method, path, body)
        self.changes += 1
        print("changed  " + text)

    def sign_in(self, secret, wait=300):
        deadline = time.monotonic() + wait
        while True:
            try:
                self.token = None
                self.token = self.call("POST", "/realms/master/protocol/openid-connect/token", form={
                    "grant_type": "client_credentials", "client_id": TEMPORARY, "client_secret": secret})["access_token"]
                return
            except (SystemExit, OSError):
                if time.monotonic() > deadline:
                    raise SystemExit("The temporary administrator could not sign in") from None
                time.sleep(5)


def differs(current, wanted):
    """Compare only what the definition sets. Keycloak adds fields and does not keep the order of lists."""
    if isinstance(wanted, dict):
        return any(differs((current or {}).get(key), value) for key, value in wanted.items())
    if isinstance(wanted, list):
        return sorted(map(str, current or [])) != sorted(map(str, wanted))
    # Some disabled options are left out of the answer.
    return (current or False) != wanted if wanted is False else current != wanted


def for_environment(realm, host, environment):
    web = next(client for client in realm["clients"] if client["clientId"] == "huellamap-web")
    local = [value for value in web["redirectUris"] if value.startswith(LOCAL) and environment == "qa"]
    origins = [f"https://{host}"] + [value.rsplit("/oidc/callback", 1)[0] for value in local]
    web["redirectUris"] = [origin + "/oidc/callback" for origin in origins]
    web["webOrigins"] = origins
    web["attributes"]["post.logout.redirect.uris"] = "##".join(origin + "/" for origin in origins)
    for client in realm["clients"]:
        variable, _ = SERVICES.get(client["clientId"], (None, None))
        if variable and os.environ.get(variable):
            client.update(enabled=True, secret=os.environ[variable])
    return realm


def reconcile(api, realm):
    path = f"/admin/realms/{realm['realm']}"
    current = api.call("GET", path)
    settings = {key: value for key, value in realm.items() if not isinstance(value, (list, dict)) or key == "supportedLocales"}
    if differs(current, settings):
        api.change("realm settings", "PUT", path, {**current, **settings})

    for role in realm["roles"]["realm"]:
        if api.call("GET", f"{path}/roles/{role['name']}", missing=True) is None:
            api.change(f"role {role['name']}", "POST", f"{path}/roles", role)
    if current["defaultRole"]["name"] != realm["defaultRole"]["name"]:
        composites = api.call("GET", f"{path}/roles/{current['defaultRole']['name']}/composites")
        if realm["defaultRole"]["name"] not in {role["name"] for role in composites}:
            role = api.call("GET", f"{path}/roles/{realm['defaultRole']['name']}")
            api.change("default role", "POST", f"{path}/roles/{current['defaultRole']['name']}/composites", [role])

    scopes = {scope["name"]: scope for scope in api.call("GET", f"{path}/client-scopes")}
    for scope in realm["clientScopes"]:
        name = scope["name"]
        if name not in scopes:
            api.change(f"scope {name}", "POST", f"{path}/client-scopes", scope)
            continue
        found = {mapper["name"]: mapper for mapper in scopes[name].get("protocolMappers", [])}
        mappers = f"{path}/client-scopes/{scopes[name]['id']}/protocol-mappers/models"
        for mapper in scope.get("protocolMappers", []):
            if mapper["name"] not in found:
                api.change(f"scope {name}: {mapper['name']}", "POST", mappers, mapper)
            elif differs(found[mapper["name"]], mapper):
                identifier = found[mapper["name"]]["id"]
                api.change(f"scope {name}: {mapper['name']}", "PUT", f"{mappers}/{identifier}", {**mapper, "id": identifier})
    scopes = {scope["name"]: scope["id"] for scope in api.call("GET", f"{path}/client-scopes")}

    for client in realm["clients"]:
        name = client["clientId"]
        found = api.call("GET", f"{path}/clients?clientId={name}")
        if not found:
            api.change(f"client {name}", "POST", f"{path}/clients", client)
            found = api.call("GET", f"{path}/clients?clientId={name}")
        found, one = found[0], f"{path}/clients/{found[0]['id']}"
        kinds = {"default": client["defaultClientScopes"], "optional": client["optionalClientScopes"]}
        wanted = {key: value for key, value in client.items() if not key.endswith("ClientScopes")}
        if differs(found, wanted):
            attributes = {**found.get("attributes", {}), **client["attributes"]}
            api.change(f"client {name}", "PUT", one, {**found, **wanted, "attributes": attributes})
        # Remove first: a scope cannot be default and optional at the same time.
        assigned = {kind: {scope["name"] for scope in api.call("GET", f"{one}/{kind}-client-scopes")} for kind in kinds}
        for kind, names in kinds.items():
            for extra in sorted(assigned[kind] - set(names)):
                api.change(f"client {name}: remove scope {extra}", "DELETE", f"{one}/{kind}-client-scopes/{scope_id(api, path, extra)}")
        for kind, names in kinds.items():
            for scope in sorted(set(names) - assigned[kind]):
                api.change(f"client {name}: {kind} scope {scope}", "PUT", f"{one}/{kind}-client-scopes/{scopes[scope]}")
        if name in SERVICES:
            service_role(api, path, one, name, client)


def service_role(api, path, client, name, definition):
    user, wanted = api.call("GET", f"{client}/service-account-user")["id"], SERVICES[name][1]
    assigned = f"{path}/users/{user}/role-mappings/realm"
    if wanted not in {role["name"] for role in api.call("GET", assigned)}:
        api.change(f"client {name}: role {wanted}", "POST", assigned, [api.call("GET", f"{path}/roles/{wanted}")])
    if definition.get("fullScopeAllowed") is False:
        # Every account receives USER by default. This leaves in the token only the roles listed here.
        allowed = f"{client}/scope-mappings/realm"
        found = {role["name"]: role for role in api.call("GET", allowed)}
        if extra := [role for role_name, role in sorted(found.items()) if role_name != wanted]:
            api.change(f"client {name}: remove roles from its token", "DELETE", allowed, extra)
        if wanted not in found:
            api.change(f"client {name}: role {wanted} in its token", "POST", allowed, [api.call("GET", f"{path}/roles/{wanted}")])


def scope_id(api, path, name):
    return next(scope["id"] for scope in api.call("GET", f"{path}/client-scopes") if scope["name"] == name)


def administrator(api, secret):
    users = "/admin/realms/master/users"
    found = api.call("GET", f"{users}?username={ADMINISTRATOR}&exact=true")
    if not found:
        api.change(f"administrator {ADMINISTRATOR}", "POST", users, {
            "username": ADMINISTRATOR, "enabled": True, "email": "admin@huellamap.invalid", "emailVerified": True,
            "firstName": "HuellaMap", "lastName": "Administrator",
            "credentials": [{"type": "password", "value": secret, "temporary": False}]})
        found = api.call("GET", f"{users}?username={ADMINISTRATOR}&exact=true")
    # Separate step, so an interrupted run is completed by the next one.
    roles = f"{users}/{found[0]['id']}/role-mappings/realm"
    if "admin" not in {role["name"] for role in api.call("GET", roles)}:
        api.change(f"administrator {ADMINISTRATOR}: role", "POST", roles, [api.call("GET", "/admin/realms/master/roles/admin")])


def main():
    base, secret = os.environ["BASE_URL"], os.environ["ADMIN_SECRET"]
    realm = json.loads(gzip.decompress(base64.b64decode(os.environ["REALM"])))
    realm = for_environment(realm, urllib.parse.urlsplit(base).netloc, os.environ["ENVIRONMENT"])
    api = Keycloak(base)
    api.sign_in(secret)
    try:
        administrator(api, secret)
        reconcile(api, realm)
        issuer = api.call("GET", f"/realms/{realm['realm']}/.well-known/openid-configuration")["issuer"]
        if issuer != f"{base}/realms/{realm['realm']}":
            raise SystemExit(f"Unexpected issuer {issuer}")
    finally:
        api.sign_in(secret)
        for client in api.call("GET", f"/admin/realms/master/clients?clientId={TEMPORARY}"):
            api.call("DELETE", f"/admin/realms/master/clients/{client['id']}")
    print(f"Realm ready; {api.changes} changes; temporary administrator deleted")


if __name__ == "__main__":
    main()
