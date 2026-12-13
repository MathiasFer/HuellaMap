#!/usr/bin/env python3
"""Regression tests for scripts/hm38-qa-keycloak-setup.py: capturing the authorization redirect.

A local server answers the Keycloak form POST the way QA does, with HTTP 302 and a Location on
the client's registered callback, for the three callback types (web loopback, Android custom
scheme, desktop loopback). Standard library only.

    python tests/identity/test_hm38_keycloak_setup.py
"""
import http.server
import importlib.util
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("hm38_setup", ROOT / "scripts" / "hm38-qa-keycloak-setup.py")
SETUP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SETUP)

ISSUER = "https://qa.huellamap.dynv6.net/auth/realms/huellamap"


class KeycloakStub(http.server.BaseHTTPRequestHandler):
    location = ""
    status = 302

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.send_response(self.status)
        self.send_header("Location", type(self).location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *_):
        return


class RedirectCaptureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), KeycloakStub)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/auth/realms/huellamap/login-actions/authenticate"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def post(self, callback, location, status=302):
        KeycloakStub.location, KeycloakStub.status = location, status
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(), SETUP._stop_at(callback))
        return opener.open(urllib.request.Request(self.url, data=b"username=u&password=p"), timeout=10)

    def response(self, callback, state="s1", **extra):
        query = {"state": state, "session_state": "x", "iss": ISSUER, "code": "c0de", **extra}
        return callback + "?" + urllib.parse.urlencode(query)

    def test_every_client_callback_is_captured_and_parsed(self):
        for client_id, callback in SETUP.CLIENTS.items():
            for status in (302, 303):
                with self.subTest(client=client_id, status=status):
                    with self.assertRaises(SETUP._Redirected) as captured:
                        self.post(callback, self.response(callback), status)
                    self.assertEqual(SETUP.parse_callback(captured.exception.url, callback, "s1", ISSUER), "c0de")

    def test_plain_urllib_rejects_the_android_scheme(self):
        """The original failure: urllib raises HTTPError 302 for com.huellamap.app://."""
        callback = SETUP.CLIENTS["huellamap-android"]
        KeycloakStub.location, KeycloakStub.status = self.response(callback), 302
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.build_opener().open(urllib.request.Request(self.url, data=b"x"), timeout=10)
        self.assertEqual(error.exception.code, 302)

    def test_redirect_to_another_custom_uri_is_not_captured(self):
        callback = SETUP.CLIENTS["huellamap-android"]
        with self.assertRaises(urllib.error.HTTPError):
            self.post(callback, self.response("com.huellamap.app://auth/other"))
        with self.assertRaises(urllib.error.HTTPError):
            self.post(callback, self.response("com.evil.app://auth/callback"))

    def test_callback_checks_before_code_exchange(self):
        callback = SETUP.CLIENTS["huellamap-desktop"]
        bad = {
            "state mismatch": self.response(callback, state="other"),
            "issuer": self.response(callback, iss="https://evil.example/auth/realms/huellamap"),
            "returned access_denied": callback + "?" + urllib.parse.urlencode(
                {"error": "access_denied", "state": "s1", "iss": ISSUER}),
            "code missing": callback + "?" + urllib.parse.urlencode({"state": "s1", "iss": ISSUER}),
            "registered callback": "http://127.0.0.1:49153/oauth/callback?state=s1&code=c",
            "registered callback ": self.response(callback) + "#fragment",
        }
        for reason, location in bad.items():
            with self.subTest(reason=reason):
                with self.assertRaises(SystemExit) as error:
                    SETUP.parse_callback(location, callback, "s1", ISSUER)
                self.assertIn(reason.strip(), str(error.exception))
        without_iss = callback + "?" + urllib.parse.urlencode({"state": "s1", "code": "c"})
        with self.assertRaises(SystemExit):
            SETUP.parse_callback(without_iss, callback, "s1", ISSUER)


if __name__ == "__main__":
    unittest.main(verbosity=2)
