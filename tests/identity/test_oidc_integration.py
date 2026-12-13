#!/usr/bin/env python3
"""Real Keycloak Authorization Code + PKCE integration test; uses Python stdlib only."""

import argparse
import base64
import http.cookiejar
import json
import os
import queue
import secrets
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


CLIENT_ID = os.environ.get("IDENTITY_CLIENT_ID", "huellamap-desktop")
REDIRECT_URI = os.environ.get("IDENTITY_REDIRECT_URI", "http://127.0.0.1:49152/oauth/callback")
CALLBACK_RESULT = queue.Queue()


class FormParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.forms = []
        self.links = []
        self.text = []
        self._form = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            self._form = {"action": attrs.get("action", ""), "inputs": {}}
            self.forms.append(self._form)
        elif tag == "input" and self._form is not None:
            name = attrs.get("name")
            if name:
                self._form["inputs"][name] = attrs.get("value", "")
        elif tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])

    def handle_endtag(self, tag):
        if tag == "form":
            self._form = None

    def handle_data(self, data):
        self.text.append(data)


class CallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        CALLBACK_RESULT.put(urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query))
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Authentication callback received. You may close this window.")

    def log_message(self, _format, *_args):
        return


class LoopbackCookieJar(http.cookiejar.CookieJar):
    def set_cookie(self, cookie):
        if cookie.secure and cookie.domain.lstrip(".") in {"127.0.0.1", "localhost"}:
            # Local HTTP integration uses loopback only; production cookies remain untouched.
            cookie.secure = False
        super().set_cookie(cookie)


class ForwardedHeaderHandler(urllib.request.BaseHandler):
    def http_request(self, request):
        request.add_header("X-Forwarded-Proto", "http")
        request.add_header("X-Forwarded-Host", "127.0.0.1:8080")
        request.add_header("X-Forwarded-Port", "8080")
        return request

    https_request = http_request


def decode_part(value):
    value += "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value.encode("ascii"))


def der_length(length):
    if length < 128:
        return bytes([length])
    encoded = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(encoded)]) + encoded


def der(tag, value):
    return bytes([tag]) + der_length(len(value)) + value


def der_integer(value):
    value = value.lstrip(b"\x00") or b"\x00"
    if value[0] & 0x80:
        value = b"\x00" + value
    return der(0x02, value)


def rsa_jwk_pem(jwk):
    modulus = decode_part(jwk["n"])
    exponent = decode_part(jwk["e"])
    rsa_key = der(0x30, der_integer(modulus) + der_integer(exponent))
    rsa_oid = bytes.fromhex("06092a864886f70d010101")
    algorithm = der(0x30, rsa_oid + der(0x05, b""))
    subject_public_key_info = der(0x30, algorithm + der(0x03, b"\x00" + rsa_key))
    encoded = base64.b64encode(subject_public_key_info).decode("ascii")
    lines = "\n".join(encoded[i : i + 64] for i in range(0, len(encoded), 64))
    return f"-----BEGIN PUBLIC KEY-----\n{lines}\n-----END PUBLIC KEY-----\n"


def assert_token(token, discovery, expected_audience, expected_nonce=None):
    parts = token.split(".")
    assert len(parts) == 3, "Keycloak returned a malformed JWT."
    header = json.loads(decode_part(parts[0]))
    claims = json.loads(decode_part(parts[1]))
    assert header.get("alg") == "RS256", "Unexpected JWT signing algorithm."
    assert claims.get("iss") == discovery["issuer"], "JWT issuer mismatch."
    assert int(claims.get("exp", 0)) > int(time.time()), "JWT is expired."
    audience = claims.get("aud", [])
    if isinstance(audience, str):
        audience = [audience]
    assert expected_audience in audience, f"JWT is missing audience {expected_audience}."

    jwks = json.loads(open_url(discovery["jwks_uri"]).read().decode("utf-8"))
    key = next((candidate for candidate in jwks["keys"] if candidate.get("kid") == header.get("kid")), None)
    assert key is not None and key.get("kty") == "RSA", "Signing key was not found in the realm JWKS."

    with __import__("tempfile").TemporaryDirectory(prefix="huellamap-jwt-") as temp_dir:
        temp = Path(temp_dir)
        public_key = temp / "public.pem"
        signed_data = temp / "signed-data"
        signature = temp / "signature.bin"
        public_key.write_text(rsa_jwk_pem(key), encoding="ascii")
        signed_data.write_bytes(f"{parts[0]}.{parts[1]}".encode("ascii"))
        signature.write_bytes(decode_part(parts[2]))
        result = subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", str(public_key), "-signature", str(signature), str(signed_data)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, "JWT signature validation failed."

    if expected_nonce is not None:
        assert claims.get("nonce") == expected_nonce, "ID token nonce mismatch."
    return claims


def open_url(url, data=None, headers=None):
    request = urllib.request.Request(url, data=data, headers=headers or {})
    handlers = []
    if os.environ.get("IDENTITY_FORWARD_HEADERS", "true").lower() == "true":
        handlers.append(ForwardedHeaderHandler())
    opener = urllib.request.build_opener(*handlers)
    return opener.open(request, timeout=20)


def make_opener():
    handlers = [urllib.request.HTTPCookieProcessor(LoopbackCookieJar())]
    if os.environ.get("IDENTITY_FORWARD_HEADERS", "true").lower() == "true":
        handlers.append(ForwardedHeaderHandler())
    return urllib.request.build_opener(*handlers)


def authorization_failure(page_url, html):
    parser = FormParser()
    parser.feed(html)
    message = " ".join(" ".join(parser.text).lower().split())
    if "invalid username or password" in message:
        return "Keycloak rejected the username or password."
    if "cookie not found" in message or "restart login cookie" in message:
        return "Keycloak could not resume the login session because a cookie was missing."
    if "account is temporarily disabled" in message or "account is disabled" in message:
        return "Keycloak returned a disabled-account message."
    if "/login-actions/required-action" in urllib.parse.urlsplit(page_url).path:
        return "Keycloak requires an additional account action before sign-in can complete."
    if any({"username", "password"}.issubset(form["inputs"]) for form in parser.forms):
        return "Keycloak returned the sign-in form again after submission."
    return "Keycloak returned a page outside the configured loopback callback."


def fetch_page(opener, url):
    try:
        with opener.open(url, timeout=30) as response:
            return response.geturl(), response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        reason = authorization_failure(error.url, body)
        raise AssertionError(f"Authorization returned HTTP {error.code}. {reason}") from None
    except (urllib.error.URLError, TimeoutError):
        raise AssertionError("Could not reach an authorization endpoint or the loopback callback.") from None



def get_form(page_url, html, required_fields):
    parser = FormParser()
    parser.feed(html)
    for form in parser.forms:
        if set(required_fields).issubset(form["inputs"]):
            return urllib.parse.urljoin(page_url, form["action"]), form["inputs"]
    raise AssertionError("Keycloak page did not contain the expected authentication form.")


def authorization_url(issuer, challenge, state, nonce, extra_scopes=()):
    return issuer.rstrip("/") + "/protocol/openid-connect/auth?" + urllib.parse.urlencode(
        {
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
            "response_type": "code",
            "scope": " ".join(("openid", "profile", "email", *extra_scopes)),
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "nonce": nonce,
        }
    )


def submit_authorization(mode, discovery, issuer, username, password, state_file, extra_scopes=()):
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        __import__("hashlib").sha256(verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    opener = make_opener()
    page_url, html = fetch_page(
        opener,
        authorization_url(issuer, challenge, state, nonce, extra_scopes),
    )
    page = FormParser()
    page.feed(html)

    if mode == "register":
        registration_url = next(
            (urllib.parse.urljoin(page_url, link) for link in page.links if "/login-actions/registration" in link),
            None,
        )
        if not registration_url:
            raise AssertionError("Self-registration link is not available on the Keycloak sign-in page.")

        page_url, html = fetch_page(opener, registration_url)
        form_url, fields = get_form(
            page_url,
            html,
            {"username", "email", "firstName", "lastName", "password", "password-confirm"},
        )
        fields.update(
            {
                "username": username,
                "email": f"{username}@example.invalid",
                "firstName": "HuellaMap",
                "lastName": "Integration",
                "password": password,
                "password-confirm": password,
                "register": "Register",
                "roles": "ADMIN,ORGANIZATION",
            }
        )
    else:
        form_url, fields = get_form(page_url, html, {"username", "password"})
        fields.update({"username": username, "password": password})

    request = urllib.request.Request(
        form_url,
        data=urllib.parse.urlencode(fields).encode("utf-8"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    final_url, response_html = fetch_page(opener, request)
    destination = urllib.parse.urlsplit(final_url)._replace(query="", fragment="")
    if destination != urllib.parse.urlsplit(REDIRECT_URI):
        raise AssertionError(authorization_failure(final_url, response_html))

    try:
        callback = CALLBACK_RESULT.get_nowait()
    except queue.Empty:
        raise AssertionError("The loopback response did not reach the callback handler.") from None
    assert callback.get("state", [None])[0] == state, "OAuth state mismatch."
    if callback.get("error"):
        raise AssertionError("Keycloak returned an OAuth error to the loopback callback.")

    assert callback.get("code"), "Authorization code was not returned."

    token_data = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "client_id": CLIENT_ID,
            "code": callback["code"][0],
            "redirect_uri": REDIRECT_URI,
            "code_verifier": verifier,
        }
    ).encode("utf-8")
    with open_url(
        discovery["token_endpoint"],
        data=token_data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    ) as response:
        tokens = json.loads(response.read().decode("utf-8"))
    access_claims = assert_token(tokens["access_token"], discovery, "reports-service")
    id_claims = assert_token(tokens["id_token"], discovery, CLIENT_ID, nonce)
    assert access_claims.get("sub") == id_claims.get("sub"), (
        "ID and access token subjects differ: "
        f"access={access_claims.get('sub')!r}, id={id_claims.get('sub')!r}, "
        f"access_claims={sorted(access_claims)}."
    )
    assert access_claims.get("sub"), "JWT subject is missing."
    if mode == "register":
        roles = set(access_claims.get("realm_access", {}).get("roles", []))
        assert roles.intersection({"USER", "ADMIN", "ORGANIZATION"}) == {"USER"}, (
            "Registration must grant only USER among the HuellaMap application roles."
        )

    if mode == "register":
        state_file.write_text(
            json.dumps({"username": username, "subject": access_claims["sub"]}),
            encoding="utf-8",
        )
    elif mode == "persisted":
        assert state_file is not None and state_file.is_file(), "Persisted login requires state from registration."
        saved = json.loads(state_file.read_text(encoding="utf-8"))
        assert access_claims["sub"] == saved["subject"], "User subject changed across Keycloak restart."
    return tokens, access_claims


def reject_password_grant(discovery, username, password):
    data = urllib.parse.urlencode(
        {
            "grant_type": "password",
            "client_id": CLIENT_ID,
            "username": username,
            "password": password,
        }
    ).encode("utf-8")
    try:
        open_url(
            discovery["token_endpoint"],
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    except urllib.error.HTTPError as error:
        assert error.code == 400, "Password grant was rejected with an unexpected error."
        return
    raise AssertionError("Resource Owner Password Credentials grant unexpectedly succeeded.")


def reject_privileged_role_assignment(discovery, access_token, subject):
    url = issuer_base(discovery) + f"/admin/realms/huellamap/users/{subject}/role-mappings/realm"
    for role in ("ADMIN", "ORGANIZATION"):
        try:
            open_url(url, data=json.dumps([{"name": role}]).encode("utf-8"), headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            })
        except urllib.error.HTTPError as error:
            assert error.code in (401, 403), "Unauthorized role assignment returned an unexpected HTTP error."
        else:
            raise AssertionError(f"A public client user could assign {role}.")


def issuer_base(discovery):
    return discovery["issuer"].rsplit("/realms/", 1)[0]


def refresh_tokens(discovery, refresh_token):
    data = urllib.parse.urlencode(
        {
            "grant_type": "refresh_token",
            "client_id": CLIENT_ID,
            "refresh_token": refresh_token,
        }
    ).encode("utf-8")
    with open_url(
        discovery["token_endpoint"],
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    ) as response:
        return json.loads(response.read().decode("utf-8"))


def logout_and_assert_refresh_revoked(discovery, refresh_token):
    data = urllib.parse.urlencode(
        {"client_id": CLIENT_ID, "refresh_token": refresh_token}
    ).encode("utf-8")
    with open_url(
        discovery["end_session_endpoint"],
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    ) as response:
        assert response.status in (200, 204), "Keycloak logout failed."
    try:
        refresh_tokens(discovery, refresh_token)
    except urllib.error.HTTPError as error:
        assert error.code == 400, "Revoked refresh token returned an unexpected error."
        return
    raise AssertionError("Refresh token remained usable after logout.")


def assert_invalid_refresh(discovery, refresh_token):
    try:
        refresh_tokens(discovery, refresh_token)
    except urllib.error.HTTPError as error:
        assert error.code == 400 and json.load(error).get("error") == "invalid_grant"
    else:
        raise AssertionError("An expired or rotated refresh token was accepted.")


def check_public_client_protocol(discovery):
    redirects = {
        "huellamap-web": "http://localhost:5173/oidc/callback",
        "huellamap-android": "com.huellamap.app://auth/callback",
        "huellamap-desktop": "http://127.0.0.1:49152/oauth/callback",
    }
    challenge = base64.urlsafe_b64encode(__import__("hashlib").sha256(b"A" * 64).digest()).decode().rstrip("=")
    for client, redirect in redirects.items():
        query = {"client_id": client, "redirect_uri": redirect, "response_type": "code",
                 "scope": "openid", "state": secrets.token_urlsafe(24), "nonce": secrets.token_urlsafe(24)}
        endpoint = discovery["authorization_endpoint"]

        def send(values):
            return make_opener().open(endpoint + "?" + urllib.parse.urlencode(values), timeout=10)

        with send(dict(query, code_challenge=challenge, code_challenge_method="S256")) as response:
            assert response.status == 200 and "kc-login" in response.read().decode("utf-8")
        for invalid in (query, dict(query, code_challenge="A" * 64, code_challenge_method="plain"),
                        dict(query, redirect_uri="http://127.0.0.1:9/unregistered",
                             code_challenge=challenge, code_challenge_method="S256")):
            # A valid redirect may receive an OAuth error instead of an HTML error page.
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, request, fp, code, message, headers, newurl):
                    return None

            opener = urllib.request.build_opener(NoRedirect())
            try:
                opener.open(endpoint + "?" + urllib.parse.urlencode(invalid), timeout=10)
            except urllib.error.HTTPError as error:
                if error.code in (302, 303):
                    reply = urllib.parse.parse_qs(urllib.parse.urlsplit(error.headers["Location"]).query)
                    assert "error" in reply and "code" not in reply, "Expected OAuth error redirect."
                else:
                    assert error.code == 400, "Unexpected authorization rejection status."
            else:
                raise AssertionError(f"{client} accepted an invalid PKCE or redirect request.")


def check_short_session(discovery, tokens, claims, mode):
    if mode == "idle-session":
        time.sleep(12)
        assert_invalid_refresh(discovery, tokens["refresh_token"])
        print("PASS: short SSO idle timeout rejects refresh")
        return
    time.sleep(max(0, claims["exp"] - time.time() + 1))
    try:
        open_url(discovery["userinfo_endpoint"], headers={"Authorization": f"Bearer {tokens['access_token']}"})
    except urllib.error.HTTPError as error:
        assert error.code == 401, "Expired access token returned an unexpected status."
    else:
        raise AssertionError("An expired access token was accepted.")
    print("PASS: real expired access token rejected by Keycloak userinfo")
    refresh = refresh_tokens(discovery, tokens["refresh_token"])
    # This refresh updates the idle time, but it cannot extend the absolute session deadline.
    time.sleep(max(0, claims["iat"] + 17 - time.time()))
    assert_invalid_refresh(discovery, refresh["refresh_token"])
    print("PASS: short absolute SSO maximum rejects refresh despite session activity")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("register", "login", "persisted", "short-session", "idle-session"), required=True)
    parser.add_argument("--state-file", type=Path, required=True)
    parser.add_argument("--validate-session-policy", action="store_true",
                        help="Validate token rotation and logout using an existing QA test account.")
    args = parser.parse_args()
    if args.validate_session_policy and args.mode != "login":
        parser.error("--validate-session-policy requires --mode login")

    issuer = os.environ.get(
        "IDENTITY_ISSUER",
        "http://127.0.0.1:8080/auth/realms/huellamap",
    ).rstrip("/")
    username = os.environ.get("IDENTITY_TEST_USERNAME", "")
    password = os.environ.get("IDENTITY_TEST_PASSWORD", "")
    assert username and password, "Disposable integration-test user credentials are not configured."

    with open_url(issuer + "/.well-known/openid-configuration") as response:
        discovery = json.loads(response.read().decode("utf-8"))
    assert discovery.get("issuer") == issuer, "Realm discovery issuer mismatch."
    assert discovery.get("authorization_endpoint", "").startswith(issuer + "/"), "Authorization endpoint missing."
    assert discovery.get("end_session_endpoint", "").endswith("/protocol/openid-connect/logout"), "Logout endpoint missing."
    print("PASS: realm discovery and issuer")

    redirect = urllib.parse.urlsplit(REDIRECT_URI)
    if redirect.hostname not in ("localhost", "127.0.0.1") or redirect.port is None:
        raise AssertionError("The OIDC callback must use an explicit loopback hostname and port.")
    callback_host = "127.0.0.1" if redirect.hostname == "localhost" else redirect.hostname
    callback_server = HTTPServer((callback_host, redirect.port), CallbackHandler)
    callback_thread = threading.Thread(target=callback_server.serve_forever, daemon=True)
    callback_thread.start()
    try:
        tokens, claims = submit_authorization(
            args.mode,
            discovery,
            issuer,
            username,
            password,
            args.state_file,
        )
        if args.mode in ("short-session", "idle-session"):
            assert int(claims["exp"]) - int(claims["iat"]) == 4
            check_short_session(discovery, tokens, claims, args.mode)
            return
        print("PASS: " + {"register": "user registration", "login": "existing user login", "persisted": "persisted user login"}[args.mode])
        print("PASS: Authorization Code + PKCE S256 and state/nonce validation")
        print("PASS: JWT signature, issuer, audience, and subject")

        if args.mode == "register":
            assert int(claims["exp"]) - int(claims["iat"]) == 300
            assert "offline_access" not in claims.get("scope", "").split()
            print("PASS: imported realm issues a 5-minute access token without offline scope")
            check_public_client_protocol(discovery)
            print("PASS: web, Android, and desktop require S256 and reject unregistered redirects")
            reject_password_grant(discovery, username, password)
            print("PASS: Resource Owner Password Credentials grant is disabled")
            reject_privileged_role_assignment(discovery, tokens["access_token"], claims["sub"])
            print("PASS: manipulated registration or role requests cannot assign ADMIN or ORGANIZATION")

        if args.validate_session_policy:
            origin = urllib.parse.urlsplit(issuer)
            reports_mine = urllib.parse.urlunsplit(
                (origin.scheme, origin.netloc, "/api/reports/mine", "", "")
            )
            with open_url(reports_mine, headers={"Authorization": "Bearer " + tokens["access_token"]}) as response:
                assert response.status == 200, "Authenticated Reports request failed."
            print("PASS: authenticated Reports request")

        if args.mode == "register" or args.validate_session_policy:
            assert int(claims["exp"]) - int(claims["iat"]) == 300
            assert "offline_access" not in claims.get("scope", "").split()
            refreshed = refresh_tokens(discovery, tokens["refresh_token"])
            refreshed_claims = assert_token(
                refreshed["access_token"],
                discovery,
                "reports-service",
            )
            assert refreshed_claims["sub"] == claims["sub"], "Refresh changed the authenticated subject."
            assert_invalid_refresh(discovery, tokens["refresh_token"])
            print("PASS: refresh rotation rejects reuse of the previous token")
            logout_and_assert_refresh_revoked(discovery, refreshed["refresh_token"])
            print("PASS: logout revokes the refresh token")
    finally:
        callback_server.shutdown()
        callback_server.server_close()
        callback_thread.join(timeout=5)


if __name__ == "__main__":
    main()
