#!/usr/bin/env python3
"""Authenticated Keycloak-to-Reports API E2E using a loopback PKCE callback."""

import binascii
import datetime
import http.server
import json
import os
import secrets
import struct
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "identity"))
os.environ.setdefault("IDENTITY_CLIENT_ID", "huellamap-web")
os.environ.setdefault("IDENTITY_REDIRECT_URI", "http://localhost:5173/oidc/callback")
os.environ.setdefault("IDENTITY_FORWARD_HEADERS", "false")

import test_oidc_integration as oidc  # noqa: E402


def request(url, method="GET", token=None, body=None, content_type=None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if content_type:
        headers["Content-Type"] = content_type
    outgoing = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(outgoing, timeout=30) as response:
            return response.status, response.read(), response.headers
    except urllib.error.HTTPError as error:
        return error.code, error.read(), error.headers


def json_request(url, method="GET", token=None, value=None):
    body = None if value is None else json.dumps(value).encode("utf-8")
    status, content, _ = request(
        url,
        method=method,
        token=token,
        body=body,
        content_type="application/json" if body is not None else None,
    )
    return status, json.loads(content) if content else None


def assert_status(actual, expected, description, response_body=b""):
    if actual != expected:
        details = response_body.decode("utf-8", errors="replace")[:1000]
        suffix = f" Response: {details}" if details else ""
        raise AssertionError(
            f"{description}: expected HTTP {expected}, received {actual}.{suffix}"
        )


def authenticate(discovery, issuer, username, password, mode, state_file):
    tokens, claims = oidc.submit_authorization(
        mode, discovery, issuer, username, password, state_file
    )
    return tokens, claims


def multipart_report(report, image):
    boundary = "----HuellaMapE2E" + secrets.token_hex(16)
    parts = [
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="report"; filename="report.json"\r\n'
        "Content-Type: application/json\r\n\r\n".encode("ascii")
        + json.dumps(report).encode("utf-8")
        + b"\r\n",
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="image"; filename="test.png"\r\n'
        "Content-Type: image/png\r\n\r\n".encode("ascii")
        + image
        + b"\r\n",
        f"--{boundary}--\r\n".encode("ascii"),
    ]
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def one_pixel_png():
    def chunk(name, data):
        body = name + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", binascii.crc32(body) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"\x00\x00"))
        + chunk(b"IEND", b"")
    )


def get_test_accounts(local_mode):
    if local_mode:
        suffix = secrets.token_hex(8)
        return (
            (f"hm26-e2e-owner-{suffix}", "Hm26!" + secrets.token_urlsafe(24), "register"),
            (f"hm26-e2e-other-{suffix}", "Hm26!" + secrets.token_urlsafe(24), "register"),
        )

    required = (
        "QA_E2E_USER_A_USERNAME",
        "QA_E2E_USER_A_PASSWORD",
        "QA_E2E_USER_B_USERNAME",
        "QA_E2E_USER_B_PASSWORD",
    )
    values = {name: os.environ.get(name, "") for name in required}
    if any(not value for value in values.values()):
        raise AssertionError("Two isolated QA E2E user accounts must be provisioned before this gate.")
    if values["QA_E2E_USER_A_USERNAME"] == values["QA_E2E_USER_B_USERNAME"]:
        raise AssertionError("The two QA E2E users must be distinct.")
    return (
        (values["QA_E2E_USER_A_USERNAME"], values["QA_E2E_USER_A_PASSWORD"], "login"),
        (values["QA_E2E_USER_B_USERNAME"], values["QA_E2E_USER_B_PASSWORD"], "login"),
    )


def assert_pilot_photo_lifecycle(api_base, token, report, image):
    deadline = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=25)
    public_report = dict(report, publishImage=True, validUntil=deadline.isoformat())
    multipart, content_type = multipart_report(public_report, image)
    status, content, _ = request(
        api_base + "/api/reports", "POST", token, multipart, content_type,
    )
    assert_status(status, 201, "Create consented pilot photo")
    created = json.loads(content)
    endpoint = api_base + f"/api/reports/{created['id']}/images/{created['images'][0]['id']}/public-url"
    status, signed = json_request(endpoint)
    assert_status(status, 200, "Issue a public photo signature")
    url = signed["url"]
    parsed = urllib.parse.urlsplit(url)
    assert parsed.scheme == "http" and parsed.netloc == "127.0.0.1:5000", "Unexpected isolated storage origin"
    duration = int(urllib.parse.parse_qs(parsed.query)["X-Amz-Expires"][0])
    assert 0 < duration <= 25, "Photo signature exceeded the report deadline"

    def fetch(url_to_test):
        try:
            return request(url_to_test)
        except OSError:
            raise AssertionError("Isolated storage request failed") from None

    status, stored, _ = fetch(url)
    assert_status(status, 200, "Redeem the signed pilot photo without a bearer token")
    assert stored == image, "The signed photo differed from the uploaded bytes"
    unsigned = urllib.parse.urlunsplit(parsed._replace(query=""))
    assert_status(fetch(unsigned)[0], 403, "Reject the unsigned storage request")
    tampered_query = urllib.parse.parse_qsl(parsed.query)
    tampered = urllib.parse.urlencode([
        (key, "0" * 64 if key == "X-Amz-Signature" else value)
        for key, value in tampered_query
    ])
    assert_status(fetch(urllib.parse.urlunsplit(parsed._replace(query=tampered)))[0], 403, "Reject a modified signature")
    remaining = (deadline - datetime.datetime.now(datetime.timezone.utc)).total_seconds()
    time.sleep(max(0, remaining) + 2)
    assert_status(fetch(url)[0], 403, "Reject the expired storage signature")
    assert_status(json_request(endpoint)[0], 404, "Refuse new signatures for the expired report")
    print("PASS: signed photo, unsigned and tampered rejection, and actual expiry")


def run():
    issuer = os.environ.get(
        "IDENTITY_ISSUER", "http://localhost:8180/auth/realms/huellamap"
    ).rstrip("/")
    api_base = os.environ.get("E2E_API_BASE_URL", "http://127.0.0.1:8082").rstrip("/")
    local_mode = urllib.parse.urlsplit(issuer).hostname in ("localhost", "127.0.0.1")
    if os.environ.get("E2E_HM36_DISPOSABLE_REALM") == "true":
        expected = "https://identity.fargate-pilot.huellamap.internal:8443/auth/realms/huellamap"
        if issuer != expected or api_base != "http://127.0.0.1:8080":
            raise AssertionError("The HM-36 registration mode is restricted to the isolated pilot.")
        local_mode = True

    with urllib.request.urlopen(issuer + "/.well-known/openid-configuration", timeout=20) as response:
        discovery = json.loads(response.read().decode("utf-8"))
    if discovery.get("issuer") != issuer:
        raise AssertionError("The configured OIDC issuer does not match realm discovery.")
    print("PASS: Keycloak realm discovery over the configured endpoint")

    redirect = urllib.parse.urlsplit(oidc.REDIRECT_URI)
    if redirect.hostname not in ("localhost", "127.0.0.1") or redirect.port is None:
        raise AssertionError("The browser OIDC callback must use an explicit loopback URI.")
    callback_host = "127.0.0.1" if redirect.hostname == "localhost" else redirect.hostname
    callback = http.server.HTTPServer((callback_host, redirect.port), oidc.CallbackHandler)
    callback_thread = threading.Thread(target=callback.serve_forever, daemon=True)
    callback_thread.start()

    owner_tokens = None
    other_tokens = None
    try:
        accounts = get_test_accounts(local_mode)
        with tempfile.TemporaryDirectory(prefix="huellamap-e2e-") as directory:
            state_file = Path(directory) / "identity-state.json" if local_mode else None
            owner_tokens, owner_claims = authenticate(
                discovery, issuer, *accounts[0], state_file
            )
            other_tokens, other_claims = authenticate(
                discovery, issuer, *accounts[1], state_file
            )
            if owner_claims["sub"] == other_claims["sub"]:
                raise AssertionError("The isolated E2E users resolved to the same subject.")
            if "USER" not in owner_claims.get("realm_access", {}).get("roles", []):
                raise AssertionError("The owner E2E user is missing the default USER role.")
            print("PASS: two distinct Authorization Code + PKCE users and JWT roles")

            expires = (
                datetime.datetime.now(datetime.timezone.utc)
                + datetime.timedelta(days=2)
            ).isoformat().replace("+00:00", "Z")
            report = {
                "type": "SIGHTED",
                "species": "DOG",
                "sex": "UNKNOWN",
                "size": "Medium",
                "ageRange": "Adult",
                "colors": ["brown"],
                "description": "Automated HM-26 API E2E report; not a real animal report.",
                "validUntil": expires,
                "locality": "HM26-E2E",
            }
            image = one_pixel_png()
            multipart, content_type = multipart_report(report, image)
            status, content, _ = request(
                api_base + "/api/reports",
                method="POST",
                token=owner_tokens["access_token"],
                body=multipart,
                content_type=content_type,
            )
            assert_status(status, 201, "Create report and upload image", content)
            created = json.loads(content)
            report_id = created["id"]
            if created.get("type") != "SIGHTED" or len(created.get("images", [])) != 1:
                raise AssertionError("Created report did not preserve SIGHTED and its uploaded image.")
            print("PASS: create SIGHTED report and persist photograph")

            status, image_data, _ = request(
                api_base
                + f"/api/reports/{report_id}/images/{created['images'][0]['id']}",
                token=owner_tokens["access_token"],
            )
            assert_status(status, 200, "Retrieve private report image")
            if image_data != image:
                raise AssertionError("Retrieved report image differs from the uploaded bytes.")
            print("PASS: retrieve private report image from object storage")

            status, listed = json_request(
                api_base + "/api/reports?type=SIGHTED&page=0&size=50"
            )
            assert_status(status, 200, "Public SIGHTED report listing")
            if not any(item.get("id") == report_id for item in listed):
                raise AssertionError("Created SIGHTED report is absent from the public listing.")

            status, mine = json_request(
                api_base + "/api/reports/mine", token=owner_tokens["access_token"]
            )
            assert_status(status, 200, "Owner report listing")
            if not any(item.get("id") == report_id for item in mine):
                raise AssertionError("Owner cannot find the created report in /mine.")
            status, other_mine = json_request(
                api_base + "/api/reports/mine", token=other_tokens["access_token"]
            )
            assert_status(status, 200, "Other user's report listing")
            if any(item.get("id") == report_id for item in other_mine):
                raise AssertionError("A different user can see the report in /mine.")
            print("PASS: public listing and owner-isolated /mine results")

            status, _ = json_request(
                api_base + f"/api/reports/{report_id}",
                method="PATCH",
                token=other_tokens["access_token"],
                value={"description": "unauthorized edit"},
            )
            assert_status(status, 403, "Reject another user's report edit")
            status, updated = json_request(
                api_base + f"/api/reports/{report_id}",
                method="PATCH",
                token=owner_tokens["access_token"],
                value={"description": "Automated HM-26 E2E report updated."},
            )
            assert_status(status, 200, "Owner report update")
            if updated.get("description") != "Automated HM-26 E2E report updated.":
                raise AssertionError("Owner report update was not persisted.")
            print("PASS: reject cross-user edit and allow owner update")

            status, closed = json_request(
                api_base + f"/api/reports/{report_id}/close",
                method="POST",
                token=owner_tokens["access_token"],
                value={"reason": "EXPIRED", "note": "Automated HM-26 E2E cleanup."},
            )
            assert_status(status, 200, "Owner close report")
            if closed.get("status") != "CLOSED":
                raise AssertionError("Owner report close did not persist the CLOSED status.")
            print("PASS: owner closes the test report")

            if os.environ.get("E2E_HM36_DISPOSABLE_REALM") == "true":
                assert_pilot_photo_lifecycle(api_base, owner_tokens["access_token"], report, image)

            for tokens in (owner_tokens, other_tokens):
                oidc.logout_and_assert_refresh_revoked(
                    discovery, tokens["refresh_token"]
                )
            print("PASS: refresh/logout lifecycle for both test users")
    finally:
        callback.shutdown()
        callback.server_close()
        callback_thread.join(timeout=5)


if __name__ == "__main__":
    run()
