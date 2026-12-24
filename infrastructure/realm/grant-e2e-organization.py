"""Gives the ORGANIZATION role to the dedicated E2E account of QA, and nothing else.

scripts/clean_account.py e2e-role passes this text to the second container of the realm task, so it works with the task that is
already deployed. The first container created a temporary administrator, and this one always deletes it. The account and the role are
fixed here on purpose. No password is read or changed, and every user and permission of both realms is compared before and after.
"""
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

ACCOUNT, ROLE = "hm57-e2e-org-9d7cfd", "ORGANIZATION"
TEMPORARY = "huellamap-realm-bootstrap"
BASE, SECRET = os.environ["BASE_URL"], os.environ["ADMIN_SECRET"]
REALM = "/admin/realms/huellamap"
token = None


def call(method, path, body=None, form=None):
    headers = {"Content-Type": "application/x-www-form-urlencoded" if form else "application/json"}
    if token and not form:
        headers["Authorization"] = f"Bearer {token}"
    data = urllib.parse.urlencode(form).encode() if form else None if body is None else json.dumps(body).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(BASE + path, data, headers, method=method), timeout=30) as response:
            return json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        # The body may repeat what was sent, so only the status is reported.
        failure = SystemExit(f"Keycloak {method} {path.split('?')[0]} failed with HTTP {error.code}")
        failure.status = error.code
        raise failure from None


def sign_in():
    global token
    token = call("POST", "/realms/master/protocol/openid-connect/token", form={
        "grant_type": "client_credentials", "client_id": TEMPORARY, "client_secret": SECRET})["access_token"]


def ordered(value):
    """Keycloak returns its sets, such as the addresses of a client, in any order."""
    if isinstance(value, dict):
        return {key: ordered(item) for key, item in value.items()}
    return sorted(map(ordered, value), key=lambda item: json.dumps(item, sort_keys=True)) if isinstance(value, list) else value


def state():
    """Fingerprint of every user, credential, role and client of both realms. Only the temporary administrator is left out."""
    found = {}
    for realm in ("master", "huellamap"):
        path = f"/admin/realms/{realm}"
        users = call("GET", f"{path}/users?max=1000&briefRepresentation=false")
        if len(users) != call("GET", f"{path}/users/count"):
            raise SystemExit(f"Not every user of {realm} could be read")
        for user in users:
            one = f"{path}/users/{user['id']}"
            found[realm, "user", user["id"]] = user
            found[realm, "credentials", user["id"]] = call("GET", f"{one}/credentials")
            found[realm, "groups", user["id"]] = call("GET", f"{one}/groups")
            roles = call("GET", f"{one}/role-mappings")
            found[realm, "client roles", user["id"]] = roles.get("clientMappings", {})
            for role in roles.get("realmMappings", []):
                found[realm, "role " + role["name"], user["id"]] = role
        for role in call("GET", f"{path}/roles?max=1000&briefRepresentation=false"):
            found[realm, "role definition", role["id"]] = role
        for client in call("GET", f"{path}/clients?max=1000"):
            if client["clientId"] != TEMPORARY:
                found[realm, "client", client["id"]] = client
    return {key: hashlib.sha256(json.dumps(ordered(value), sort_keys=True).encode()).hexdigest() for key, value in found.items()}


def grant():
    if os.environ["ENVIRONMENT"] != "qa":
        raise SystemExit("This only exists for QA")
    users = [user for user in call("GET", f"{REALM}/users?username={ACCOUNT}&exact=true") if user["username"] == ACCOUNT]
    if len(users) != 1 or not users[0]["enabled"]:
        raise SystemExit("The dedicated E2E account does not exist or is disabled")
    user, before = users[0]["id"], state()
    own = {kind[5:] for realm, kind, one in before if one == user and realm == "huellamap" and kind.startswith("role ")}
    if own - {"default-roles-huellamap", "USER", ROLE}:
        raise SystemExit("The account has other roles, so it is not the dedicated one")
    role = call("GET", f"{REALM}/roles/{ROLE}")
    if role["composite"]:
        raise SystemExit(f"{ROLE} includes other roles")
    if ROLE not in own:
        call("POST", f"{REALM}/users/{user}/role-mappings/realm", [role])
    after = state()
    changed = {key for key in {*before, *after} if before.get(key) != after.get(key)}
    if changed != (set() if ROLE in own else {("huellamap", "role " + ROLE, user)}):
        kinds = ", ".join(sorted(f"{realm} {kind}" for realm, kind, _ in changed))
        raise SystemExit(f"UNEXPECTED differences: {kinds}. Compare the database with its backup")
    print(f"{ROLE} {'was already assigned' if ROLE in own else 'assigned'}; {len(before)} other items compared, 0 changes")


def remove():
    sign_in()
    for client in call("GET", f"/admin/realms/master/clients?clientId={TEMPORARY}"):
        call("DELETE", f"/admin/realms/master/clients/{client['id']}")
    try:
        sign_in()
    except SystemExit as error:
        if getattr(error, "status", None) in (400, 401):
            print("Temporary administrator deleted, and it cannot sign in")
            return
        raise
    raise SystemExit("The temporary administrator still works")


for attempt in range(60):
    try:
        sign_in()
        break
    except (SystemExit, OSError):
        time.sleep(5)
else:
    raise SystemExit("The temporary administrator could not sign in")
try:
    grant()
finally:
    remove()
