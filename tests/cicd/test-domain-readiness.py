"""Isolated tests for the TLS probe and staged university configuration."""

from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[2]
PROBE = ROOT / "scripts" / "check-tls-expiry.py"
SPEC = importlib.util.spec_from_file_location("tls_probe", PROBE)
TLS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(TLS)


class DomainReadinessTest(unittest.TestCase):
    def test_expiry_alert_boundary(self):
        now = datetime(2026, 12, 12, tzinfo=timezone.utc)
        self.assertEqual(TLS.expiry_status(now + timedelta(days=30), now, 30)["status"], "alert")
        self.assertEqual(TLS.expiry_status(now + timedelta(days=30, seconds=1), now, 30)["status"], "ok")

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL required for isolated TLS rotation rehearsal")
    def test_rotation_revalidates_trust_hostname_and_expiry(self):
        with tempfile.TemporaryDirectory() as location:
            directory = Path(location)
            old_cert, old_key = self.make_certificate(directory, "old", "localhost", 2)
            renewed_cert, renewed_key = self.make_certificate(directory, "renewed", "localhost", 60)
            self.assertEqual(self.probe_leaf(old_cert, old_key, "localhost", old_cert)["status"], "alert")
            result = self.probe_leaf(renewed_cert, renewed_key, "localhost", renewed_cert)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["tlsVersion"], "TLSv1.2")
            with self.assertRaises(ssl.SSLCertVerificationError):
                self.probe_leaf(renewed_cert, renewed_key, "wrong.example", renewed_cert)
            with self.assertRaises(ssl.SSLCertVerificationError):
                self.probe_leaf(renewed_cert, renewed_key, "localhost", old_cert)

    @staticmethod
    def make_certificate(directory, name, hostname, days):
        cert, key = directory / f"{name}.pem", directory / f"{name}.key"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256",
             "-days", str(days), "-subj", f"/CN={hostname}", "-addext", f"subjectAltName=DNS:{hostname}",
             "-keyout", str(key), "-out", str(cert)],
            check=True, capture_output=True, timeout=15,
        )
        return cert, key

    @staticmethod
    def probe_leaf(cert, key, hostname, trust):
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.minimum_version = ssl.TLSVersion.TLSv1_2
        server.load_cert_chain(cert, key)

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.settimeout(5)
            listener.listen()

            def serve():
                with listener.accept()[0] as peer:
                    peer.settimeout(5)
                    try:
                        with server.wrap_socket(peer, server_side=True):
                            pass
                    except ssl.SSLError:
                        pass  # The negative probes intentionally reject the peer.

            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            try:
                return TLS.inspect(hostname, "127.0.0.1", listener.getsockname()[1], trust, 5, 30, True)
            finally:
                thread.join(6)

    def test_staged_qa_configuration_preserves_issuer_and_native_callbacks(self):
        staged = json.loads((ROOT / "infrastructure/terraform/environments/qa/university-origin.staged.json").read_text())
        realm_file = ROOT / "services/identity-service/realm/huellamap-realm.json"
        realm = json.loads(realm_file.read_text(encoding="utf-8"))
        clients = {client["clientId"]: client for client in realm["clients"]}
        origin = staged["publicOrigin"]
        issuer = f"{origin}/auth/realms/huellamap"
        self.assertEqual(staged["status"], "staged")
        self.assertEqual(staged["environment"], "qa")
        self.assertIs(staged["requiresVerifiedOriginTls"], True)
        self.assertEqual(staged["identity"]["KC_HOSTNAME"], f"{origin}/auth")
        self.assertEqual(staged["reports"]["OIDC_ISSUER_URI"], issuer)
        self.assertEqual(staged["reports"]["OIDC_JWKS_URI"], f"{issuer}/protocol/openid-connect/certs")
        self.assertEqual(staged["frontend"]["VITE_OIDC_AUTHORITY"], issuer)
        self.assertEqual(staged["webClient"]["addWebOrigins"], [origin])
        self.assertEqual(staged["webClient"]["addRedirectUris"], [f"{origin}/oidc/callback"])
        self.assertEqual(staged["webClient"]["addPostLogoutRedirectUris"], [f"{origin}/"])
        self.assertNotIn(origin, clients["huellamap-web"]["webOrigins"])
        self.assertFalse(any(staged["academicDemo"].values()))
        for client_id, config in staged["nativeClients"].items():
            client = clients[client_id]
            self.assertIn(config["callback"], client["redirectUris"])
            self.assertEqual(config["logout"], client["attributes"]["post.logout.redirect.uris"])
            self.assertEqual(client["attributes"]["pkce.code.challenge.method"], "S256")


if __name__ == "__main__":
    unittest.main(verbosity=2)
