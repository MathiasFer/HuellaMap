import hashlib
import http.server
import json
import os
import re
from pathlib import Path
import secrets
import tempfile
import threading
import urllib.request

import oidc
PREFIX = os.environ["HM36_KEYCLOAK_REALM_URL"]
if not re.fullmatch(r"https://10\.10\.[0-9.]+:8446/auth/realms/huellamap", PREFIX):
    raise SystemExit("Use the isolated Keycloak issuer")
import sys
NODES = tuple(sys.argv[1:])
if len(NODES) != 2 or not all(re.fullmatch(r"10\.10\.[0-9.]+", ip) for ip in NODES):
    raise SystemExit("Use two private pilot addresses")


def select(index):
    # The HTTPS issuer stays identical while the private probe changes backend.
    pending = Path("identity-target.next")
    pending.write_text(NODES[index] + "\n")
    pending.replace("identity-target")


def get(url):
    with urllib.request.urlopen(url, timeout=10) as result:
        return json.load(result)


def witness(index):
    select(index)
    discovered = get(PREFIX + "/.well-known/openid-configuration")
    assert discovered["issuer"] == PREFIX
    keys = sorted(get(discovered["jwks_uri"])["keys"], key=lambda x: x["kid"])
    assert keys
    return discovered, hashlib.sha256(json.dumps(keys, sort_keys=True).encode()).digest()


def run():
    first, key1 = witness(0)
    second, key2 = witness(1)
    assert key1 == key2
    assert all(first[k] == second[k] for k in ("authorization_endpoint", "token_endpoint", "end_session_endpoint"))
    print("IDENTITY_ISSUER_AND_JWKS_MATCH_ON_TWO_NODES", flush=True)
    select(0)
    username = "hm36-fargate-" + secrets.token_hex(7)
    password = "Probe!" + secrets.token_hex(24)
    with http.server.HTTPServer(("127.0.0.1",49152), oidc.CallbackHandler) as callback:
        thread = threading.Thread(target=callback.serve_forever,daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as folder:
                tokens, claims = oidc.submit_authorization("register", first, PREFIX, username,
                                                          password, Path(folder) / "state.json")
            assert claims["exp"] - claims["iat"] == 300
            select(1)
            renewed = oidc.refresh_tokens(second, tokens["refresh_token"])
            assert renewed["refresh_token"] != tokens["refresh_token"]
            select(0)
            oidc.assert_invalid_refresh(first, tokens["refresh_token"])
            select(1)
            oidc.logout_and_assert_refresh_revoked(second, renewed["refresh_token"])
        finally:
            callback.shutdown()
            thread.join(timeout=5)
    print("KEYCLOAK_NODE_A_PKCE_NODE_B_REFRESH_NODE_A_REPLAY_REJECTED_NODE_B_LOGOUT", flush=True)


try:
    run()
except Exception as error:
    frame = __import__("traceback").extract_tb(error.__traceback__)[-1]
    print(type(error).__name__, frame.name, frame.lineno, flush=True)
    raise SystemExit(1)
