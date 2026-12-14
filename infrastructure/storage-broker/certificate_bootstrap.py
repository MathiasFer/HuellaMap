#!/usr/bin/env python3
"""Issue the broker CA and local server/client certificates, then publish reports material."""

import argparse
import base64
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import secrets
import time

import boto3
from botocore.exceptions import ClientError
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

CA_DAYS = 3650
SERVER_DAYS = 30
CLIENT_DAYS = 365
REPORTS_URI = "urn:huellamap:reports:storage-pilot"
STORAGE = Path("/etc/hm36-storage")
ISSUER = Path("/etc/hm36-storage-issuer")


def key():
    return ec.generate_private_key(ec.SECP256R1())


def pem_certificate(certificate):
    return certificate.public_bytes(serialization.Encoding.PEM).decode()


def pem_key(private_key):
    return private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


def name(common_name):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def make_ca():
    private_key = key()
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name("HuellaMap storage broker CA"))
        .issuer_name(name("HuellaMap storage broker CA"))
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=CA_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(False, False, False, False, False, True, True, False, False),
            critical=True,
        )
        .sign(private_key, hashes.SHA256())
    )
    return certificate, private_key


def make_leaf(private_key, common_name, issuer, issuer_key, days, extensions):
    now = datetime.now(timezone.utc)
    builder = (
        x509.CertificateBuilder()
        .subject_name(name(common_name))
        .issuer_name(issuer.subject)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(True, False, False, False, False, False, False, False, False),
            critical=True,
        )
    )
    for extension in extensions:
        builder = builder.add_extension(extension, critical=False)
    return builder.sign(issuer_key, hashes.SHA256())


def ssm_get(client, parameter):
    try:
        return client.get_parameter(Name=parameter, WithDecryption=True)["Parameter"]["Value"]
    except ClientError as error:
        if error.response["Error"]["Code"] == "ParameterNotFound":
            return None
        raise


def ssm_put(client, parameter, value, overwrite=False):
    try:
        client.put_parameter(Name=parameter, Type="SecureString", Value=value, Overwrite=overwrite)
    except ClientError as error:
        if overwrite or error.response["Error"]["Code"] != "ParameterAlreadyExists":
            raise


def ensure_ca(client, prefix):
    parameter = f"{prefix}/ca"
    existing = ssm_get(client, parameter)
    if existing:
        data = json.loads(existing)
    else:
        certificate, private_key = make_ca()
        ssm_put(client, parameter, json.dumps({
            "ca.crt": pem_certificate(certificate),
            "ca.key": pem_key(private_key),
        }))
        data = json.loads(ssm_get(client, parameter))
    return (
        x509.load_pem_x509_certificate(data["ca.crt"].encode()),
        serialization.load_pem_private_key(data["ca.key"].encode(), password=None),
    )


def wait_for_ca(client, prefix):
    for _ in range(120):
        value = ssm_get(client, f"{prefix}/ca")
        if value:
            data = json.loads(value)
            return (
                x509.load_pem_x509_certificate(data["ca.crt"].encode()),
                serialization.load_pem_private_key(data["ca.key"].encode(), password=None),
            )
        time.sleep(5)
    raise RuntimeError("Timed out waiting for the broker CA")


def install_local(ca_certificate, ca_key, dns_name):
    server_key = key()
    server_certificate = make_leaf(
        server_key,
        "HuellaMap storage broker",
        ca_certificate,
        ca_key,
        SERVER_DAYS,
        [
            x509.SubjectAlternativeName([x509.DNSName(dns_name)]),
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
        ],
    )
    directory = STORAGE / "tls-v1"
    directory.mkdir(parents=True, exist_ok=True, mode=0o750)
    (directory / "server.crt").write_text(pem_certificate(server_certificate))
    (directory / "server.key").write_text(pem_key(server_key))
    (directory / "clients-ca.crt").write_text(pem_certificate(ca_certificate))
    current = STORAGE / "tls-current"
    if current.is_symlink() or current.exists():
        current.unlink()
    current.symlink_to("tls-v1")
    ISSUER.mkdir(parents=True, exist_ok=True, mode=0o700)
    (ISSUER / "renewal-ca.crt").write_text(pem_certificate(ca_certificate))
    (ISSUER / "renewal-ca.key").write_text(pem_key(ca_key))


def publish_reports(client, reports_prefix, ca_certificate, ca_key):
    client_key = key()
    client_certificate = make_leaf(
        client_key,
        "HuellaMap Reports",
        ca_certificate,
        ca_key,
        CLIENT_DAYS,
        [
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]),
            x509.SubjectAlternativeName([x509.UniformResourceIdentifier(REPORTS_URI)]),
        ],
    )
    password = secrets.token_hex(24)
    identity = pkcs12.serialize_key_and_certificates(
        b"reports",
        client_key,
        client_certificate,
        [ca_certificate],
        serialization.BestAvailableEncryption(password.encode()),
    )
    ssm_put(client, f"{reports_prefix}/BROKER_CLIENT_P12", base64.b64encode(identity).decode(), overwrite=True)
    ssm_put(client, f"{reports_prefix}/BROKER_STORE_PASSWORD", password, overwrite=True)
    ssm_put(client, f"{reports_prefix}/BROKER_SERVER_CA", pem_certificate(ca_certificate), overwrite=True)
    ssm_put(client, f"{reports_prefix}/BROKER_RENEWAL_CA", pem_certificate(ca_certificate), overwrite=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=("primary", "secondary"), required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--prefix", required=True)
    parser.add_argument("--reports-prefix")
    parser.add_argument("--dns", required=True)
    args = parser.parse_args()
    client = boto3.client("ssm", region_name=args.region)
    if args.role == "primary":
        ca_certificate, ca_key = ensure_ca(client, args.prefix)
    else:
        ca_certificate, ca_key = wait_for_ca(client, args.prefix)
    install_local(ca_certificate, ca_key, args.dns)
    if args.role == "primary":
        publish_reports(client, args.reports_prefix or f"{args.prefix}/reports", ca_certificate, ca_key)


if __name__ == "__main__":
    main()
