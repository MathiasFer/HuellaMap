"""Issue a short-lived Reports client certificate after authenticated CSR admission."""

from datetime import timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

REPORTS_CLIENT_URI = "urn:huellamap:reports:storage-pilot"
MAX_CSR_BYTES = 4096


def issue_reports_client_certificate(csr_der, issuer, signing_key, now):
    """Sign a DER CSR. Only call from a broker-authenticated renewal channel."""
    if not 0 < len(csr_der) <= MAX_CSR_BYTES:
        raise ValueError("Invalid certificate request size")
    request = x509.load_der_x509_csr(csr_der)
    key = request.public_key()
    if not request.is_signature_valid or not isinstance(key, ec.EllipticCurvePublicKey):
        raise ValueError("Invalid certificate request proof of possession")
    if not isinstance(key.curve, ec.SECP256R1) or request.extensions:
        raise ValueError("Unsupported certificate request")
    constraints = issuer.extensions.get_extension_for_class(x509.BasicConstraints).value
    key_usage = issuer.extensions.get_extension_for_class(x509.KeyUsage).value
    if not constraints.ca or not key_usage.key_cert_sign:
        raise ValueError("Invalid renewal issuer")
    if issuer.public_key().public_numbers() != signing_key.public_key().public_numbers():
        raise ValueError("Renewal issuer and key do not match")
    if not issuer.not_valid_before_utc <= now < issuer.not_valid_after_utc:
        raise ValueError("Renewal issuer is outside its validity window")
    expires = min(now + timedelta(hours=24), issuer.not_valid_after_utc)
    if expires - now < timedelta(minutes=5):
        raise ValueError("Renewal issuer is too close to expiration")
    return (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "HuellaMap Reports")]))
        .issuer_name(issuer.subject)
        .public_key(key)
        .serial_number(x509.random_serial_number())
        .not_valid_before(max(now - timedelta(seconds=30), issuer.not_valid_before_utc))
        .not_valid_after(expires)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(True, False, False, False, False, False, False, False, False),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=True)
        .add_extension(
            x509.SubjectAlternativeName([x509.UniformResourceIdentifier(REPORTS_CLIENT_URI)]),
            critical=False,
        )
        .sign(signing_key, hashes.SHA256())
        .public_bytes(serialization.Encoding.PEM)
    )
