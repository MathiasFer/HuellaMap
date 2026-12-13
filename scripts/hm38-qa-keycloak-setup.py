#!/usr/bin/env python3
"""HM-38: prepare QA Keycloak and the GitHub qa environment for the live integration suite.

Run by an operator with QA Keycloak administration rights (master realm, admin-cli). It:

1. reconciles the analytics-service-audience optional client scope with the canonical realm
   (services/identity-service/realm/huellamap-realm.json): audience analytics-service in access
   tokens only, never in ID tokens;
2. offers it as an optional scope to huellamap-web, huellamap-android and huellamap-desktop and
   checks that the three stay public clients with PKCE S256 and their redirect URIs;
3. creates a disposable ORGANIZATION account (no ADMIN) with a generated password and stores
   QA_E2E_ORG_USERNAME / QA_E2E_ORG_PASSWORD in the GitHub qa environment through stdin;
4. checks the two USER accounts (enabled, verified, no pending action, USER without
   ORGANIZATION or ADMIN) when their usernames are given;
5. signs the ORGANIZATION account in with Authorization Code + PKCE and checks the access token
   audiences and roles.

Credentials are read with hidden prompts or from the environment (QA_KEYCLOAK_ADMIN_USERNAME,
QA_KEYCLOAK_ADMIN_PASSWORD) and no password, token or secret value is printed. It changes only
the realm objects listed above. Use --check to change nothing and only report.

The token check needs no local HTTP listener: the Keycloak redirect to each client's registered
callback is captured without being followed and the code is exchanged directly, so a busy
loopback port (for example 5173 held by a local stack) does not matter.

Usage:
    python scripts/hm38-qa-keycloak-setup.py [--check] [--user-a NAME --user-b NAME]
    python scripts/hm38-qa-keycloak-setup.py --validate-only [--user-a NAME --user-b NAME]
        [--rotate-org-password]

--validate-only changes nothing: it reports the scope, clients and accounts, finds the existing
hm38-e2e-org-* account and signs it in through the web, Android and desktop clients. The
ORGANIZATION password is read from QA_E2E_ORG_PASSWORD or a hidden prompt; only when it is not
known any more, --rotate-org-password resets that same account's password and updates only the
QA_E2E_ORG_PASSWORD secret.
"""
import argparse
import hashlib
import getpass
import json
import os
import secrets
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://qa.huellamap.dynv6.net"
BASE = ORIGIN + "/auth"
REALM = "huellamap"
SCOPE = "analytics-service-audience"
CLIENTS = {
    "huellamap-web": "http://localhost:5173/oidc/callback",
    "huellamap-android": "com.huellamap.app://auth/callback",
    "huellamap-desktop": "http://127.0.0.1:49152/oauth/callback",
}
APP_ROLES = {"USER", "ORGANIZATION", "ADMIN"}
GH = "gh"  # resolved to a full path by preflight()


def preflight(need_github):
    """Everything the run depends on, checked before any credential is asked for or changed.

    Token signatures are verified in Python (tests/identity/test_oidc_integration.verify_rs256),
    so no openssl or other external tool is needed; only the GitHub CLI when secrets are written.
    """
    global GH
    problems = []
    try:
        oidc = _oidc()
        assert callable(getattr(oidc, "verify_rs256", None)), "verify_rs256 missing"
    except Exception as error:  # noqa: BLE001 - reported as a preflight problem
        problems.append(f"OIDC test helper not importable: {error}")
    try:
        issuer = f"{BASE}/realms/{REALM}"
        with urllib.request.urlopen(issuer + "/.well-known/openid-configuration", timeout=20) as response:
            discovery = json.load(response)
        with urllib.request.urlopen(discovery["jwks_uri"], timeout=20) as response:
            keys = json.load(response)["keys"]
        signing = [key for key in keys if key.get("kty") == "RSA" and key.get("use", "sig") == "sig"
                   and key.get("alg", "RS256") == "RS256"
                   and len(base64url_decode(key["n"])) * 8 >= 2048]
        if not signing:
            problems.append("the realm publishes no RS256 signing key of 2048 bits or more")
    except Exception as error:  # noqa: BLE001
        problems.append(f"QA realm discovery/JWKS unreachable over verified TLS: {error}")
    if need_github:
        found = shutil.which("gh")
        if not found:
            problems.append("GitHub CLI 'gh' not found on PATH")
        else:
            GH = found
            if subprocess.run([GH, "auth", "status"], capture_output=True, text=True).returncode != 0:
                problems.append("gh is not signed in (run: gh auth login)")
            else:
                listed = subprocess.run([GH, "secret", "list", "--env", "qa"], capture_output=True, text=True,
                                        cwd=ROOT)
                if listed.returncode != 0:
                    problems.append("gh cannot list the qa environment secrets of this repository")
                elif "QA_E2E_ORG_PASSWORD" not in listed.stdout and "QA_E2E_ORG_USERNAME" not in listed.stdout:
                    print("INFO qa environment has no QA_E2E_ORG_* secrets yet")
    if problems:
        raise SystemExit("Preflight failed; nothing was changed:\n  - " + "\n  - ".join(problems))
    print("OK preflight: OIDC helper, QA realm and RS256 keys over TLS (stdlib verification, no openssl)"
          + (f", GitHub CLI signed in with qa secrets access" if need_github else ""))


def base64url_decode(value):
    import base64
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


class Admin:
    def __init__(self, username, password):
        status, body = self.call("POST", "/realms/master/protocol/openid-connect/token", form={
            "grant_type": "password", "client_id": "admin-cli", "username": username, "password": password})
        if status != 200:
            raise SystemExit(f"Admin sign-in failed (HTTP {status}, {(body or {}).get('error')}).")
        self.token = body["access_token"]

    def call(self, method, path, data=None, form=None):
        headers, payload = {}, None
        if getattr(self, "token", None):
            headers["Authorization"] = "Bearer " + self.token
        if form is not None:
            payload, headers["Content-Type"] = urllib.parse.urlencode(form).encode(), "application/x-www-form-urlencoded"
        elif data is not None:
            payload, headers["Content-Type"] = json.dumps(data).encode(), "application/json"
        request = urllib.request.Request(BASE + path, data=payload, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                raw = response.read()
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as error:
            raw = error.read()
            try:
                return error.code, json.loads(raw)
            except ValueError:
                return error.code, None

    def ok(self, method, path, data=None, expected=(200, 201, 204)):
        status, body = self.call(method, path, data)
        if status not in expected:
            raise SystemExit(f"{method} {path}: HTTP {status} {(body or {}).get('errorMessage', '')}")
        return body

    def realm(self, path):
        return f"/admin/realms/{REALM}{path}"


def canonical_scope():
    realm = json.loads((ROOT / "services/identity-service/realm/huellamap-realm.json").read_text(encoding="utf-8"))
    return next(scope for scope in realm["clientScopes"] if scope["name"] == SCOPE)


def reconcile_scope(admin, check):
    wanted = canonical_scope()
    mapper = wanted["protocolMappers"][0]
    scopes = admin.ok("GET", admin.realm("/client-scopes"))
    current = next((scope for scope in scopes if scope["name"] == SCOPE), None)
    if current is None:
        if check:
            print(f"MISSING client scope {SCOPE}")
            return None
        body = {key: wanted[key] for key in ("name", "description", "protocol", "attributes")}
        admin.ok("POST", admin.realm("/client-scopes"), body)
        current = next(scope for scope in admin.ok("GET", admin.realm("/client-scopes")) if scope["name"] == SCOPE)
        print(f"CREATED client scope {SCOPE}")
    elif not check and any(current.get("attributes", {}).get(k) != v for k, v in wanted["attributes"].items()):
        current["attributes"] = {**current.get("attributes", {}), **wanted["attributes"]}
        admin.ok("PUT", admin.realm(f"/client-scopes/{current['id']}"), current)
        print(f"UPDATED client scope {SCOPE} attributes")

    mappers = admin.ok("GET", admin.realm(f"/client-scopes/{current['id']}/protocol-mappers/models"))
    audience = [m for m in mappers if m["protocolMapper"] == "oidc-audience-mapper"]
    good = [m for m in audience if m["config"].get("included.custom.audience") == "analytics-service"
            and m["config"].get("access.token.claim") == "true" and m["config"].get("id.token.claim") == "false"]
    if not good:
        if check:
            print("MISSING or wrong analytics-service audience mapper")
        else:
            for wrong in audience:
                admin.ok("DELETE", admin.realm(f"/client-scopes/{current['id']}/protocol-mappers/models/{wrong['id']}"))
            body = {key: mapper[key] for key in ("name", "protocol", "protocolMapper", "consentRequired", "config")}
            admin.ok("POST", admin.realm(f"/client-scopes/{current['id']}/protocol-mappers/models"), body)
            print("SET audience mapper: analytics-service, access token yes, ID token no")
    else:
        print("OK audience mapper: analytics-service, access token yes, ID token no")
    return current["id"]


def reconcile_clients(admin, scope_id, check):
    for client_id, redirect in CLIENTS.items():
        found = admin.ok("GET", admin.realm("/clients?" + urllib.parse.urlencode({"clientId": client_id})))
        if not found:
            raise SystemExit(f"Client {client_id} not found in the QA realm.")
        client = found[0]
        problems = []
        if not client.get("publicClient"):
            problems.append("not public")
        if client.get("attributes", {}).get("pkce.code.challenge.method") != "S256":
            problems.append("PKCE S256 not enforced")
        if not client.get("standardFlowEnabled") or client.get("directAccessGrantsEnabled") or client.get("implicitFlowEnabled"):
            problems.append("flows differ from Authorization Code only")
        if redirect not in client.get("redirectUris", []):
            problems.append(f"redirect {redirect} missing")
        print(f"{'OK' if not problems else 'CHECK'} {client_id}: {', '.join(problems) or 'public, PKCE S256, code flow, redirect registered'}")
        optional = {scope["name"] for scope in admin.ok("GET", admin.realm(f"/clients/{client['id']}/optional-client-scopes"))}
        if SCOPE in optional:
            print(f"OK {client_id}: {SCOPE} is optional")
        elif check or scope_id is None:
            print(f"MISSING {client_id}: {SCOPE} not optional")
        else:
            admin.ok("PUT", admin.realm(f"/clients/{client['id']}/optional-client-scopes/{scope_id}"))
            print(f"ADDED {client_id}: {SCOPE} as optional scope")


def realm_roles(admin, user_id):
    return {role["name"] for role in admin.ok("GET", admin.realm(f"/users/{user_id}/role-mappings/realm/composite"))}


# Policy for the ORGANIZATION test account, applied alike to its effective role mappings and to
# its access tokens. Keycloak gives every account the realm default role (canonical defaultRole
# USER; Keycloak also creates default-roles-<realm>, offline_access and uma_authorization), and
# the default role usually carries the account console's self-service client roles. These are
# accepted after verify_inherited_roles() has checked what they grant; anything else is elevated.
KEYCLOAK_BUILTIN_REALM_ROLES = {"offline_access", "uma_authorization", f"default-roles-{REALM}"}
ORG_ALLOWED_REALM_ROLES = {"ORGANIZATION", "USER"} | KEYCLOAK_BUILTIN_REALM_ROLES
SELF_SERVICE_CLIENT_ROLES = {"account": {"view-profile", "manage-account", "manage-account-links",
                                         "view-applications", "view-consent", "manage-consent",
                                         "view-groups", "delete-account"}}


def org_access_problems(realm_role_names, client_roles):
    """client_roles: {clientId: set of role names}, effective."""
    realm_role_names = set(realm_role_names)
    problems = []
    if "ORGANIZATION" not in realm_role_names:
        problems.append("ORGANIZATION missing")
    if "ADMIN" in realm_role_names:
        problems.append("ADMIN present")
    extra = sorted(realm_role_names - ORG_ALLOWED_REALM_ROLES - {"ADMIN"})
    if extra:
        problems.append(f"unexpected realm roles {extra}")
    for client, roles in sorted(client_roles.items()):
        unexpected = sorted(set(roles) - SELF_SERVICE_CLIENT_ROLES.get(client, set()))
        if unexpected:
            label = "administrative" if client == "realm-management" else "unexpected"
            problems.append(f"{label} client roles {client}:{unexpected}")
    return problems


def client_ids(admin):
    return {client["id"]: client["clientId"] for client in admin.ok("GET", admin.realm("/clients?max=500"))}


def effective_client_roles(admin, user_id, clients):
    result = {}
    for uuid, client_id in clients.items():
        roles = admin.ok("GET", admin.realm(f"/users/{user_id}/role-mappings/clients/{uuid}/composite"))
        if roles:
            result[client_id] = {role["name"] for role in roles}
    return result


def verify_inherited_roles(admin, clients):
    """What the accepted roles grant: plain roles must not be composite, and the default role may
    contain only accepted realm roles and self-service client roles."""
    problems = []
    default_role = (admin.ok("GET", admin.realm("")).get("defaultRole") or {}).get("name", f"default-roles-{REALM}")
    print(f"INFO realm default role: {default_role}")
    if default_role in {"ORGANIZATION", "ADMIN"}:
        problems.append(f"the realm default role is {default_role}")
    for name in sorted(ORG_ALLOWED_REALM_ROLES - {default_role}):
        status, role = admin.call("GET", admin.realm(f"/roles/{urllib.parse.quote(name)}"))
        if status == 200 and role.get("composite"):
            problems.append(f"realm role {name} is composite")
    status, composites = admin.call("GET", admin.realm(f"/roles/{urllib.parse.quote(default_role)}/composites"))
    if status == 200:
        realm = {role["name"] for role in composites if not role.get("clientRole")}
        client = {}
        for role in composites:
            if role.get("clientRole"):
                client.setdefault(clients.get(role["containerId"], role["containerId"]), set()).add(role["name"])
        extra = sorted(realm - (ORG_ALLOWED_REALM_ROLES - {"ORGANIZATION"}))
        if extra:
            problems.append(f"default role grants realm roles {extra}")
        problems += [f"default role: {problem}" for problem in org_access_problems({"ORGANIZATION"}, client)]
    return problems


def realm_requires_verified_email(admin):
    return bool(admin.ok("GET", admin.realm("")).get("verifyEmail"))


def check_user(admin, label, username, expected, verify_email=False):
    found = admin.ok("GET", admin.realm("/users?" + urllib.parse.urlencode({"username": username, "exact": "true"})))
    if not found:
        print(f"MISSING {label}: account not found")
        return False
    user = found[0]
    roles = realm_roles(admin, user["id"]) & APP_ROLES
    problems = []
    if not user.get("enabled"):
        problems.append("disabled")
    if not user.get("emailVerified") and verify_email:
        problems.append("email not verified and the realm requires it")
    if user.get("requiredActions"):
        problems.append(f"pending actions {user['requiredActions']}")
    if roles != expected:
        problems.append(f"application roles {sorted(roles)} (expected {sorted(expected)})")
    email = "verified" if user.get("emailVerified") else "unverified (allowed: realm verifyEmail is off)"
    print(f"{'OK' if not problems else 'CHECK'} {label}: {', '.join(problems) or f'enabled, email {email}, roles {sorted(roles)}'}")
    return not problems


def create_org_account(admin):
    username = "hm38-e2e-org-" + secrets.token_hex(4)
    password = secrets.token_urlsafe(30) + "!A1"
    admin.ok("POST", admin.realm("/users"), {
        "username": username, "email": f"{username}@example.invalid", "emailVerified": True, "enabled": True,
        "firstName": "HM38", "lastName": "QA Organization", "requiredActions": [],
        "attributes": {"huellamap_test_account": ["HM-38 disposable QA E2E account"]},
        "credentials": [{"type": "password", "value": password, "temporary": False}]})
    user = admin.ok("GET", admin.realm("/users?" + urllib.parse.urlencode({"username": username, "exact": "true"})))[0]
    role = admin.ok("GET", admin.realm("/roles/ORGANIZATION"))
    admin.ok("POST", admin.realm(f"/users/{user['id']}/role-mappings/realm"), [role])
    roles = realm_roles(admin, user["id"]) & APP_ROLES
    if "ADMIN" in roles or "ORGANIZATION" not in roles:
        raise SystemExit(f"Unexpected roles for the ORGANIZATION account: {sorted(roles)}")
    print(f"CREATED ORGANIZATION account (roles {sorted(roles)}); username stored as a secret only")
    return username, password


def store_secrets(username, password):
    for name, value in (("QA_E2E_ORG_USERNAME", username), ("QA_E2E_ORG_PASSWORD", password)):
        subprocess.run([GH, "secret", "set", name, "--env", "qa"], input=value, text=True, check=True,
                       stdout=subprocess.DEVNULL, cwd=ROOT)
        print(f"SET GitHub qa environment secret {name}")


class _Redirected(Exception):
    def __init__(self, url):
        super().__init__("redirected")
        self.url = url


def _same_endpoint(url, callback):
    """Exact scheme, host, port and path of the registered callback; no extra fragment."""
    got, want = urllib.parse.urlsplit(url), urllib.parse.urlsplit(callback)
    return ((got.scheme, got.netloc, got.path) == (want.scheme, want.netloc, want.path)
            and not got.fragment)


def _stop_at(callback):
    """Captures the redirect to the registered callback from the Location header before urllib
    checks its scheme (urllib refuses to follow custom schemes such as com.huellamap.app://)."""
    class Handler(urllib.request.HTTPRedirectHandler):
        def http_error_302(self, req, fp, code, msg, headers):
            location = headers.get("Location") or headers.get("URI")
            if location:
                location = urllib.parse.urljoin(req.full_url, location)
                if _same_endpoint(location, callback):
                    fp.read()
                    fp.close()
                    raise _Redirected(location)
            return super().http_error_302(req, fp, code, msg, headers)
        http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302
    return Handler


def parse_callback(location, callback, state, issuer):
    """Checks the authorization response before the code is exchanged (RFC 6749 4.1.2, RFC 9207)."""
    if not _same_endpoint(location, callback):
        raise SystemExit(f"redirect is not the registered callback {callback}")
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query, keep_blank_values=True)
    if query.get("error"):
        raise SystemExit(f"Keycloak returned {query['error'][0]}")
    if query.get("state") != [state]:
        raise SystemExit("state mismatch")
    if query.get("iss") != [issuer]:
        raise SystemExit("authorization response issuer (iss) missing or different")
    code = query.get("code", [])
    if len(code) != 1 or not code[0]:
        raise SystemExit("authorization code missing or repeated")
    return code[0]


def _oidc():
    os.environ.setdefault("IDENTITY_FORWARD_HEADERS", "false")
    sys.path.insert(0, str(ROOT / "tests" / "identity"))
    import test_oidc_integration as oidc
    return oidc


def validate_client(oidc, discovery, client_id, callback, username, password):
    verifier = secrets.token_urlsafe(64)
    challenge = base64url(hashlib.sha256(verifier.encode("ascii")).digest())
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    url = discovery["authorization_endpoint"] + "?" + urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": callback, "response_type": "code",
        "scope": f"openid profile email {SCOPE}", "code_challenge": challenge,
        "code_challenge_method": "S256", "state": state, "nonce": nonce})
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(), _stop_at(callback))
    with opener.open(url, timeout=30) as response:
        page_url, html = response.geturl(), response.read().decode("utf-8", errors="replace")
    form_url, fields = oidc.get_form(page_url, html, {"username", "password"})
    fields.update({"username": username, "password": password})
    try:
        with opener.open(urllib.request.Request(form_url, data=urllib.parse.urlencode(fields).encode()), timeout=30) as response:
            raise SystemExit(f"{client_id}: {oidc.authorization_failure(response.geturl(), response.read().decode('utf-8', 'replace'))}")
    except _Redirected as redirected:
        try:
            code = parse_callback(redirected.url, callback, state, discovery["issuer"])
        except SystemExit as error:
            raise SystemExit(f"{client_id}: {error}") from None
    with urllib.request.urlopen(urllib.request.Request(discovery["token_endpoint"], data=urllib.parse.urlencode({
            "grant_type": "authorization_code", "client_id": client_id, "code": code,
            "redirect_uri": callback, "code_verifier": verifier}).encode()), timeout=30) as response:
        tokens = json.load(response)
    access = oidc.assert_token(tokens["access_token"], discovery, "analytics-service")
    oidc.assert_token(tokens["access_token"], discovery, "reports-service")
    id_claims = oidc.assert_token(tokens["id_token"], discovery, client_id, nonce)
    id_aud = id_claims.get("aud")
    id_aud = [id_aud] if isinstance(id_aud, str) else id_aud or []
    aud = access.get("aud")
    aud = sorted([aud] if isinstance(aud, str) else aud or [])
    token_roles = set(access.get("realm_access", {}).get("roles", []))
    roles = sorted(token_roles & APP_ROLES)
    assert "analytics-service" not in id_aud, f"{client_id}: the ID token carries the analytics audience"
    token_clients = {client: set(value.get("roles", [])) for client, value in (access.get("resource_access") or {}).items()}
    problems = org_access_problems(token_roles, token_clients)
    assert not problems, f"{client_id}: {', '.join(problems)}"
    assert access.get("azp") == client_id and access.get("sub") == id_claims.get("sub"), f"{client_id}: azp/sub"
    oidc.CLIENT_ID = client_id
    oidc.logout_and_assert_refresh_revoked(discovery, tokens["refresh_token"])
    print(f"OK {client_id}: PKCE S256 sign-in, access aud={aud}, ID aud={sorted(id_aud)}, roles={roles}, "
          "signature/issuer/expiry/nonce valid, refresh revoked at logout")


def base64url(raw):
    import base64
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def validate_tokens(username, password, clients=None):
    oidc = _oidc()
    issuer = f"{BASE}/realms/{REALM}"
    with urllib.request.urlopen(issuer + "/.well-known/openid-configuration", timeout=20) as response:
        discovery = json.load(response)
    assert discovery["issuer"] == issuer, "issuer mismatch"
    for client_id in clients or list(CLIENTS):
        validate_client(oidc, discovery, client_id, CLIENTS[client_id], username, password)


def existing_org_account(admin):
    found = [user for user in admin.ok("GET", admin.realm("/users?" + urllib.parse.urlencode(
        {"search": "hm38-e2e-org-", "max": "10"}))) if user["username"].startswith("hm38-e2e-org-")]
    if len(found) != 1:
        raise SystemExit(f"Expected exactly one hm38-e2e-org-* account, found {len(found)}.")
    user = found[0]
    effective = realm_roles(admin, user["id"])
    clients = client_ids(admin)
    problems = (org_access_problems(effective, effective_client_roles(admin, user["id"], clients))
                + verify_inherited_roles(admin, clients))
    if problems or not user.get("enabled") or user.get("requiredActions"):
        raise SystemExit(f"The ORGANIZATION account is not ready: {', '.join(problems) or 'roles ok'}, "
                         f"enabled {user.get('enabled')}, actions {user.get('requiredActions')}")
    print(f"OK existing ORGANIZATION account: enabled, application roles {sorted(effective & APP_ROLES)} "
          "plus verified default roles, no ADMIN or elevated client roles, no pending action")
    return user


def rotate_org_password(admin, user):
    password = secrets.token_urlsafe(30) + "!A1"
    admin.ok("PUT", admin.realm(f"/users/{user['id']}/reset-password"),
             {"type": "password", "value": password, "temporary": False})
    subprocess.run([GH, "secret", "set", "QA_E2E_ORG_PASSWORD", "--env", "qa"], input=password, text=True,
                   check=True, stdout=subprocess.DEVNULL, cwd=ROOT)
    print("ROTATED the existing ORGANIZATION password and updated only QA_E2E_ORG_PASSWORD")
    return password


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="report only; change nothing")
    parser.add_argument("--user-a", help="username of QA_E2E_USER_A (checked, not changed)")
    parser.add_argument("--user-b", help="username of QA_E2E_USER_B (checked, not changed)")
    parser.add_argument("--skip-org", action="store_true", help="do not create the ORGANIZATION account")
    parser.add_argument("--validate-only", action="store_true",
                        help="change nothing; validate the existing ORGANIZATION account through all clients")
    parser.add_argument("--rotate-org-password", action="store_true",
                        help="with --validate-only: reset the existing account's password and its secret")
    parser.add_argument("--clients", type=lambda value: [c.strip() for c in value.split(",") if c.strip()],
                        help="with --validate-only: comma-separated subset of " + ",".join(CLIENTS))
    args = parser.parse_args()
    if args.clients and (not args.validate_only or set(args.clients) - set(CLIENTS)):
        raise SystemExit("--clients needs --validate-only and only these clients: " + ", ".join(CLIENTS))
    if args.rotate_org_password and not args.validate_only:
        raise SystemExit("--rotate-org-password is only valid with --validate-only.")
    writes_secrets = not args.check and not args.skip_org and (not args.validate_only or args.rotate_org_password)
    preflight(writes_secrets)
    username = os.environ.get("QA_KEYCLOAK_ADMIN_USERNAME") or input("QA Keycloak admin username: ")
    password = os.environ.get("QA_KEYCLOAK_ADMIN_PASSWORD") or getpass.getpass("QA Keycloak admin password: ")
    admin = Admin(username, password)
    del password

    report_only = args.check or args.validate_only
    scope_id = reconcile_scope(admin, report_only)
    reconcile_clients(admin, scope_id, report_only)
    verify_email = realm_requires_verified_email(admin)
    print(f"INFO realm verifyEmail={verify_email}")
    for label, name in (("QA_E2E_USER_A", args.user_a), ("QA_E2E_USER_B", args.user_b)):
        if name:
            check_user(admin, label, name, {"USER"}, verify_email)
        else:
            print(f"NOT CHECKED {label} (pass --user-a/--user-b)")
    if args.validate_only:
        user = existing_org_account(admin)
        if args.rotate_org_password:
            org_password = rotate_org_password(admin, user)
        else:
            org_password = os.environ.get("QA_E2E_ORG_PASSWORD") or getpass.getpass("QA_E2E_ORG password: ")
        validate_tokens(user["username"], org_password, args.clients)
        print("OK Keycloak prerequisite for HM-38")
        return
    if args.check or args.skip_org:
        return
    org_username, org_password = create_org_account(admin)
    store_secrets(org_username, org_password)
    validate_tokens(org_username, org_password)


if __name__ == "__main__":
    main()
