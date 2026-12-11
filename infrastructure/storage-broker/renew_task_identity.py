"""Renew the current Reports credential through the private mTLS broker."""

import argparse
from datetime import datetime, timedelta, timezone
import fcntl
import http.client
import os
from pathlib import Path
import ssl
import tempfile
import time
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from client_certificate import REPORTS_CLIENT_URI

MAX_CERT_BYTES = 4096


def verify_certificate(leaf, issuer, key, now):
    leaf.verify_directly_issued_by(issuer)
    san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    usage = leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    constraints = leaf.extensions.get_extension_for_class(x509.BasicConstraints).value
    if (list(san) != [x509.UniformResourceIdentifier(REPORTS_CLIENT_URI)]
            or list(usage) != [ExtendedKeyUsageOID.CLIENT_AUTH] or constraints.ca
            or leaf.public_key().public_numbers() != key.public_key().public_numbers()
            or not leaf.not_valid_before_utc <= now < leaf.not_valid_after_utc
            or leaf.not_valid_after_utc > min(now + timedelta(hours=24), issuer.not_valid_after_utc)):
        raise ValueError("Certificate violates Reports renewal policy")


def install(identity_path, data):
    descriptor, name = tempfile.mkstemp(prefix=".reports-identity-", dir=identity_path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, identity_path)
        directory = os.open(identity_path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(name).unlink(missing_ok=True)


def renew(only_when_due=False):
    identity = Path(os.environ["REPORTS_STORAGE_BROKER_IDENTITY"])
    password = os.environ["REPORTS_STORAGE_BROKER_STORE_PASSWORD"].encode()
    origin = urlsplit(os.environ["REPORTS_STORAGE_BROKER_ORIGIN"])
    if (origin.scheme != "https" or not origin.hostname or origin.username
            or origin.password or origin.path not in ("", "/") or origin.query or origin.fragment):
        raise ValueError("Invalid broker origin")
    ca = x509.load_pem_x509_certificate(Path(os.environ["REPORTS_RENEWAL_ISSUER_CA"]).read_bytes())
    with identity.with_suffix(".renew.lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        key, certificate, chain = pkcs12.load_key_and_certificates(identity.read_bytes(), password)
        if key is None or certificate is None:
            raise ValueError("Current client identity is unavailable")
        if only_when_due and certificate.not_valid_after_utc - datetime.now(timezone.utc) > timedelta(hours=6):
            return False
        candidate_key = ec.generate_private_key(ec.SECP256R1())
        csr = (
            x509.CertificateSigningRequestBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "HuellaMap Reports")]))
            .sign(candidate_key, hashes.SHA256())
            .public_bytes(serialization.Encoding.DER)
        )
        tls = ssl.create_default_context(cafile=os.environ["REPORTS_RENEWAL_SERVER_CA"])
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        with tempfile.TemporaryDirectory(prefix="reports-renewal-") as temp:
            cert_file = Path(temp) / "cert.pem"
            key_file = Path(temp) / "key.pem"
            cert_file.write_bytes(b"".join(c.public_bytes(serialization.Encoding.PEM)
                                          for c in (certificate, *(chain or []))))
            key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                                   serialization.PrivateFormat.PKCS8,
                                                   serialization.NoEncryption()))
            tls.load_cert_chain(cert_file, key_file)
        connection = http.client.HTTPSConnection(origin.hostname, origin.port, context=tls, timeout=8)
        try:
            connection.request("POST", "/renew-client-certificate", body=csr,
                               headers={"Content-Type": "application/pkcs10"})
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError("Renewal request rejected")
            body = response.read(MAX_CERT_BYTES + 1)
            if not 0 < len(body) <= MAX_CERT_BYTES:
                raise ValueError("Invalid renewal certificate size")
        finally:
            connection.close()
        leaf = x509.load_pem_x509_certificate(body)
        verify_certificate(leaf, ca, candidate_key, datetime.now(timezone.utc))
        install(identity, pkcs12.serialize_key_and_certificates(
            b"reports", candidate_key, leaf, [ca], serialization.BestAvailableEncryption(password)
        ))
        return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true", help="Renew before expiry without restarting Reports.")
    watch = parser.parse_args().watch
    os.umask(0o077)
    while True:
        try:
            if renew(only_when_due=watch):
                print("Reports certificate renewed", flush=True)
        except Exception:
            if not watch:
                raise SystemExit("Reports certificate renewal failed") from None
            print("Reports certificate renewal failed", flush=True)
        if not watch:
            break
        time.sleep(60)
