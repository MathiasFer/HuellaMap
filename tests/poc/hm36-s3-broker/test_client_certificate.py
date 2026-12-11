import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

source = Path(__file__).resolve().parents[3] / "infrastructure/storage-broker/client_certificate.py"
spec = importlib.util.spec_from_file_location("client_certificate", source)
certificates = importlib.util.module_from_spec(spec)
spec.loader.exec_module(certificates)


class ReportsCsrTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.issuer_key = ec.generate_private_key(ec.SECP256R1())
        self.client_key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "QA pilot issuer")])
        self.issuer = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(self.issuer_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(self.now - timedelta(hours=1))
            .not_valid_after(self.now + timedelta(hours=12))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False),
                           critical=True)
            .sign(self.issuer_key, hashes.SHA256())
        )

    def csr(self, extension=False):
        builder = x509.CertificateSigningRequestBuilder().subject_name(
            x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Untrusted request name")])
        )
        if extension:
            builder = builder.add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
        return builder.sign(self.client_key, hashes.SHA256()).public_bytes(serialization.Encoding.DER)

    def test_issues_only_fixed_identity_with_original_public_key(self):
        result = certificates.issue_reports_client_certificate(self.csr(), self.issuer, self.issuer_key, self.now)
        issued = x509.load_pem_x509_certificate(result)
        issued.verify_directly_issued_by(self.issuer)
        self.assertEqual(issued.public_key().public_numbers(), self.client_key.public_key().public_numbers())
        self.assertEqual(issued.not_valid_after_utc, self.issuer.not_valid_after_utc)
        self.assertEqual(list(issued.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value),
                         [ExtendedKeyUsageOID.CLIENT_AUTH])
        self.assertEqual(
            issued.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(
                x509.UniformResourceIdentifier
            ), [certificates.REPORTS_CLIENT_URI]
        )

    def test_rejects_bad_proof_and_requested_extensions(self):
        csr = self.csr()
        for candidate in (csr[:-1] + bytes([csr[-1] ^ 1]), self.csr(extension=True)):
            with self.subTest():
                with self.assertRaises(ValueError):
                    certificates.issue_reports_client_certificate(candidate, self.issuer, self.issuer_key, self.now)

    def test_rejects_expired_issuer(self):
        with self.assertRaises(ValueError):
            certificates.issue_reports_client_certificate(
                self.csr(), self.issuer, self.issuer_key, self.now + timedelta(days=1)
            )


if __name__ == "__main__":
    unittest.main()
