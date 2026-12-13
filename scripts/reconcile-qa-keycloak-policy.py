#!/usr/bin/env python3
"""Reconcile the QA Keycloak session policy through the Admin REST API."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import urllib.error
import urllib.parse
import urllib.request

FIELDS = ("accessTokenLifespan", "revokeRefreshToken", "refreshTokenMaxReuse",
          "ssoSessionIdleTimeout", "ssoSessionMaxLifespan")
EXPECTED = dict(zip(FIELDS, (300, True, 0, 1800, 86400)))
BASE = "http://127.0.0.1:8081/auth"
REALM = "/admin/realms/huellamap"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(opener, path, method="GET", token=None, data=None, form=None):
    headers = {}
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif data is not None:
        data = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    try:
        with opener.open(urllib.request.Request(BASE + path, data, headers, method=method),
                         timeout=15) as response:
            return json.loads(response.read()) if response.status != 204 else None
    except urllib.error.HTTPError as error:
        raise SystemExit(f"Keycloak {method} failed with HTTP {error.code}.") from None
    except OSError:
        raise SystemExit(f"Keycloak {method} transport failed.") from None


def local_admin():
    container = subprocess.check_output(
        ["docker", "ps", "-q", "--filter", "label=com.docker.compose.project=huellamap-qa-app",
         "--filter", "label=com.docker.compose.service=identity-service"], text=True,
    ).split()
    if len(container) != 1:
        raise SystemExit("Expected one running QA Identity container.")
    raw = subprocess.check_output(["docker", "inspect", "--format", "{{json .Config.Env}}", container[0]])
    config = dict(item.split("=", 1) for item in json.loads(raw))
    username, password = (config.get(name) for name in
                          ("KC_BOOTSTRAP_ADMIN_USERNAME", "KC_BOOTSTRAP_ADMIN_PASSWORD"))
    if not username or not password:
        raise SystemExit("QA Identity admin credentials are unavailable.")
    return username, password


def witness(opener, token):
    clients = request(opener, REALM + "/clients?max=1000", token=token)
    public = {}
    for c in clients:
        if c.get("clientId") in ("huellamap-web", "huellamap-android", "huellamap-desktop"):
            public[c["clientId"]] = {
                "pkce": (c.get("attributes") or {}).get("pkce.code.challenge.method"),
                "public": c.get("publicClient"),
                "redirectUris": sorted(c.get("redirectUris") or []),
                "webOrigins": sorted(c.get("webOrigins") or []),
            }
    if len(public) != 3 or any(item["pkce"] != "S256" or not item["public"] for item in public.values()):
        raise SystemExit("QA public OIDC clients differ from the approved PKCE contract.")
    oidc = request(opener, "/realms/huellamap/.well-known/openid-configuration")
    keys = request(opener, "/realms/huellamap/protocol/openid-connect/certs")
    return {
        "issuer": oidc["issuer"],
        "clients": public,
        "jwks_sha256": hashlib.sha256(
            json.dumps(sorted(keys["keys"], key=lambda key: key["kid"]), sort_keys=True).encode()
        ).hexdigest(),
    }


def backup(path, document):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as output:
        json.dump(document, output, indent=2, sort_keys=True)
        output.write("\n")
        output.flush()
        os.fsync(output.fileno())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("--expected-issuer", required=True)
    args = parser.parse_args()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    username, password = local_admin()
    token = request(opener, "/realms/master/protocol/openid-connect/token", "POST",
                    form={"grant_type": "password", "client_id": "admin-cli",
                          "username": username, "password": password})["access_token"]
    realm = request(opener, REALM, token=token)
    if realm.get("realm") != "huellamap":
        raise SystemExit("Unexpected target realm.")
    before = {name: realm.get(name) for name in FIELDS}
    evidence = witness(opener, token)
    if evidence["issuer"] != args.expected_issuer:
        raise SystemExit("Unexpected QA OIDC issuer.")
    backup(args.backup, {"policy": before, **evidence})
    patch = {name: value for name, value in EXPECTED.items() if before[name] != value}
    print(json.dumps({"before": before, "planned_changes": patch}), flush=True)
    if args.apply and patch:
        request(opener, REALM, "PUT", token=token, data=patch)
    if args.apply:
        realm = request(opener, REALM, token=token)
        after = {name: realm.get(name) for name in FIELDS}
        if after != EXPECTED or witness(opener, token) != evidence:
            raise SystemExit("Policy or unchanged OIDC settings did not verify.")
        print(json.dumps({"after": after, "changed": bool(patch), "oidc_unchanged": True}))


if __name__ == "__main__":
    main()
