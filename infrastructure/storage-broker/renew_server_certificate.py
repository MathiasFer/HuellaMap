#!/usr/bin/env python3
"""Renew the broker server certificate without restarting the listener."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import shutil
import ssl

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

STORAGE = Path(os.environ.get("STORAGE_CERTIFICATE_PATH", "/etc/hm36-storage"))
ISSUER = Path("/etc/hm36-storage-issuer")
SERVER_DAYS = 30
RENEW_BEFORE = timedelta(days=7)


def pem_certificate(certificate):
    return certificate.public_bytes(serialization.Encoding.PEM).decode()


def pem_key(private_key):
    return private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


def current_generation():
    current = STORAGE / "tls-current"
    if not current.exists():
        return None
    return current.resolve(strict=True)


def next_directory():
    generations = []
    for path in STORAGE.iterdir():
        if path.name.startswith("tls-v") and path.name[5:].isdigit():
            generations.append(int(path.name[5:]))
    directory = STORAGE / f"tls-v{max(generations, default=0) + 1}"
    directory.mkdir(mode=0o750)
    return directory


def main():
    dns_name = os.environ["STORAGE_SERVER_DNS"]
    current = current_generation()
    if current is None:
        raise SystemExit("No current broker certificate generation")
    certificate = x509.load_pem_x509_certificate((current / "server.crt").read_bytes())
    if certificate.not_valid_after_utc - datetime.now(timezone.utc) > RENEW_BEFORE:
        return
    ca_certificate = x509.load_pem_x509_certificate((ISSUER / "renewal-ca.crt").read_bytes())
    ca_key = serialization.load_pem_private_key(
        (ISSUER / "renewal-ca.key").read_bytes(), password=None
    )
    server_key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc)
    leaf = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "HuellaMap storage broker")]))
        .issuer_name(ca_certificate.subject)
        .public_key(server_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=SERVER_DAYS))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(True, False, False, False, False, False, False, False, False),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
        )
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(dns_name)]), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    directory = next_directory()
    (directory / "server.crt").write_text(pem_certificate(leaf))
    (directory / "server.key").write_text(pem_key(server_key))
    shutil.copy2(current / "clients-ca.crt", directory / "clients-ca.crt")
    try:
        # The umask removes the group bits given to mkdir, and the broker reads as that group.
        os.chmod(directory, 0o750)
        shutil.chown(directory, group="hm36-storage")
        for name in ("server.crt", "server.key", "clients-ca.crt"):
            os.chmod(directory / name, 0o640)
            shutil.chown(directory / name, group="hm36-storage")
    except LookupError:
        pass
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(directory / "server.crt", directory / "server.key")
    pending = STORAGE / ".tls-current.pending"
    pending.unlink(missing_ok=True)
    pending.symlink_to(directory.name)
    os.replace(pending, STORAGE / "tls-current")


if __name__ == "__main__":
    os.umask(0o077)
    main()
