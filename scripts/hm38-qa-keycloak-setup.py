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

Usage:
    python scripts/hm38-qa-keycloak-setup.py [--check] [--user-a NAME --user-b NAME]
"""
import argparse
import base64
import getpass
import http.server
import json
import os
import secrets
import subprocess
import sys
import threading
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


def check_user(admin, label, username, expected):
    found = admin.ok("GET", admin.realm("/users?" + urllib.parse.urlencode({"username": username, "exact": "true"})))
    if not found:
        print(f"MISSING {label}: account not found")
        return False
    user = found[0]
    roles = realm_roles(admin, user["id"]) & APP_ROLES
    problems = []
    if not user.get("enabled"):
        problems.append("disabled")
    if not user.get("emailVerified"):
        problems.append("email not verified")
    if user.get("requiredActions"):
        problems.append(f"pending actions {user['requiredActions']}")
    if roles != expected:
        problems.append(f"application roles {sorted(roles)} (expected {sorted(expected)})")
    print(f"{'OK' if not problems else 'CHECK'} {label}: {', '.join(problems) or 'enabled, verified, roles ' + str(sorted(roles))}")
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
        subprocess.run(["gh", "secret", "set", name, "--env", "qa"], input=value, text=True, check=True,
                       stdout=subprocess.DEVNULL)
        print(f"SET GitHub qa environment secret {name}")


def validate_tokens(username, password):
    os.environ.setdefault("IDENTITY_CLIENT_ID", "huellamap-web")
    os.environ.setdefault("IDENTITY_REDIRECT_URI", CLIENTS["huellamap-web"])
    os.environ.setdefault("IDENTITY_FORWARD_HEADERS", "false")
    sys.path.insert(0, str(ROOT / "tests" / "identity"))
    import test_oidc_integration as oidc

    issuer = f"{BASE}/realms/{REALM}"
    with urllib.request.urlopen(issuer + "/.well-known/openid-configuration", timeout=20) as response:
        discovery = json.load(response)
    server = http.server.HTTPServer(("127.0.0.1", 5173), oidc.CallbackHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        tokens, claims = oidc.submit_authorization("login", discovery, issuer, username, password, None,
                                                   extra_scopes=(SCOPE,))
        id_claims = json.loads(base64.urlsafe_b64decode(tokens["id_token"].split(".")[1] + "==="))
        audiences = claims.get("aud")
        audiences = sorted([audiences] if isinstance(audiences, str) else audiences or [])
        id_audiences = id_claims.get("aud")
        id_audiences = sorted([id_audiences] if isinstance(id_audiences, str) else id_audiences or [])
        roles = sorted(set(claims.get("realm_access", {}).get("roles", [])) & APP_ROLES)
        print(f"TOKEN access aud={audiences} roles={roles} scope_has_{SCOPE}={SCOPE in claims.get('scope', '').split()}")
        print(f"TOKEN id aud={id_audiences}")
        assert "analytics-service" in audiences and "reports-service" in audiences, "access token audiences"
        assert "analytics-service" not in id_audiences, "the ID token must not carry the analytics audience"
        assert roles == ["ORGANIZATION"], "ORGANIZATION only"
        oidc.logout_and_assert_refresh_revoked(discovery, tokens["refresh_token"])
        print("OK PKCE sign-in, audiences, roles and refresh revocation at logout")
    finally:
        server.shutdown()
        server.server_close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="report only; change nothing")
    parser.add_argument("--user-a", help="username of QA_E2E_USER_A (checked, not changed)")
    parser.add_argument("--user-b", help="username of QA_E2E_USER_B (checked, not changed)")
    parser.add_argument("--skip-org", action="store_true", help="do not create the ORGANIZATION account")
    args = parser.parse_args()
    username = os.environ.get("QA_KEYCLOAK_ADMIN_USERNAME") or input("QA Keycloak admin username: ")
    password = os.environ.get("QA_KEYCLOAK_ADMIN_PASSWORD") or getpass.getpass("QA Keycloak admin password: ")
    admin = Admin(username, password)
    del password

    scope_id = reconcile_scope(admin, args.check)
    reconcile_clients(admin, scope_id, args.check)
    for label, name in (("QA_E2E_USER_A", args.user_a), ("QA_E2E_USER_B", args.user_b)):
        if name:
            check_user(admin, label, name, {"USER"})
        else:
            print(f"NOT CHECKED {label} (pass --user-a/--user-b)")
    if args.check or args.skip_org:
        return
    org_username, org_password = create_org_account(admin)
    store_secrets(org_username, org_password)
    validate_tokens(org_username, org_password)


if __name__ == "__main__":
    main()
