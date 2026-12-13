"""Exercise the production renewal protocol over real TLS and a Unix socket."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import socketserver
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "infrastructure/storage-broker"))
import renewal_client
import renewal_issuer
import renew_task_identity
import server


class RenewalIntegrationTest(unittest.TestCase):
    def test_renews_over_mutual_tls_and_keeps_private_key_local(self):
        now = datetime.now(timezone.utc)
        issuer_key = ec.generate_private_key(ec.SECP256R1())
        issuer_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Isolated renewal test")])

        def cert_builder(name, public_key):
            return (x509.CertificateBuilder().subject_name(name).issuer_name(issuer_name)
                    .public_key(public_key).serial_number(x509.random_serial_number())
                    .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=12)))

        issuer = (cert_builder(issuer_name, issuer_key.public_key())
                  .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                  .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False),
                                 critical=True)
                  .sign(issuer_key, hashes.SHA256()))

        def leaf(san, usage):
            key = ec.generate_private_key(ec.SECP256R1())
            name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, san.value)])
            cert = (cert_builder(name, key.public_key())
                    .add_extension(x509.SubjectAlternativeName([san]), critical=False)
                    .add_extension(x509.ExtendedKeyUsage([usage]), critical=False)
                    .sign(issuer_key, hashes.SHA256()))
            return key, cert

        server_key, server_cert = leaf(x509.DNSName("localhost"), ExtendedKeyUsageOID.SERVER_AUTH)
        original_key, original_cert = leaf(
            x509.UniformResourceIdentifier(renew_task_identity.REPORTS_CLIENT_URI), ExtendedKeyUsageOID.CLIENT_AUTH
        )
        unauthorized_key, unauthorized_cert = leaf(
            x509.UniformResourceIdentifier("urn:other-service"), ExtendedKeyUsageOID.CLIENT_AUTH
        )
        password = b"isolated-fixture"

        def bundle(key, certificate):
            return pkcs12.serialize_key_and_certificates(
                b"fixture", key, certificate, [issuer], serialization.BestAvailableEncryption(password)
            )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generation = root / "tls-current"
            generation.mkdir()
            ca = generation / "clients-ca.crt"
            ca.write_bytes(issuer.public_bytes(serialization.Encoding.PEM))
            (generation / "server.crt").write_bytes(server_cert.public_bytes(serialization.Encoding.PEM))
            (generation / "server.key").write_bytes(server_key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            ))
            identity = root / "identity.p12"
            identity.write_bytes(bundle(original_key, original_cert))
            issuer_socket = str(root / "renew.sock")
            with socketserver.UnixStreamServer(issuer_socket, renewal_issuer.RenewalRequest) as signer:
                signer.issuer = issuer
                signer.signing_key = issuer_key
                signer.broker_uid = os.getuid()
                with server.Server(("127.0.0.1", 0), None) as broker:
                    settings = {
                        "REPORTS_CSR_RENEWAL_ENABLED": "true",
                        "REPORTS_STORAGE_BROKER_IDENTITY": str(identity),
                        "REPORTS_STORAGE_BROKER_STORE_PASSWORD": password.decode(),
                        "REPORTS_STORAGE_BROKER_ORIGIN": f"https://localhost:{broker.server_port}",
                        "REPORTS_RENEWAL_SERVER_CA": str(ca),
                        "REPORTS_RENEWAL_ISSUER_CA": str(ca),
                    }
                    with (patch.object(server, "ROOT", root),
                          patch.object(renewal_client, "SOCKET", issuer_socket),
                          patch.dict(os.environ, settings)):
                        threads = [Thread(target=component.serve_forever, daemon=True)
                                   for component in (signer, broker)]
                        for thread in threads:
                            thread.start()
                        try:
                            original_inode = identity.stat().st_ino
                            renew_task_identity.renew()
                            key, issued, _ = pkcs12.load_key_and_certificates(identity.read_bytes(), password)
                            self.assertNotEqual(original_cert.serial_number, issued.serial_number)
                            self.assertNotEqual(original_key.public_key().public_numbers(),
                                                key.public_key().public_numbers())
                            self.assertNotEqual(original_inode, identity.stat().st_ino)
                            # Reuse the renewed identity on the same HTTPS server.
                            renew_task_identity.renew()
                            identity.write_bytes(bundle(unauthorized_key, unauthorized_cert))
                            rejected = identity.read_bytes()
                            with self.assertRaises((ValueError, OSError)):
                                renew_task_identity.renew()
                            self.assertEqual(identity.read_bytes(), rejected)
                        finally:
                            broker.shutdown()
                            signer.shutdown()
                            for thread in threads:
                                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
