#!/usr/bin/env python3
"""Provision missing disposable HM-36 QA parameters without exposing values."""

import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile

ACCOUNT = "485209667102"
HOSTNAME = "identity.fargate-pilot.huellamap.internal"
IDENTITY = "/huellamap/qa/identity-ecs-pilot/"
REPORTS = "/huellamap/qa/reports-real-pilot/"


def aws(*args):
    env = os.environ.copy()
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_SECURITY_TOKEN"):
        env.pop(name, None)
    result = subprocess.run(
        ["aws", "--profile", "huellamap-qa", "--region", "us-east-1", "--output", "json", *args],
        env=env, capture_output=True, text=True, check=False,
    )
    if result.returncode:
        raise SystemExit(f"QA AWS operation failed: {args[0]} {args[1]}")
    return json.loads(result.stdout)


def parameters(prefix):
    response = aws(
        "ssm", "describe-parameters", "--parameter-filters",
        f"Key=Name,Option=BeginsWith,Values={prefix}",
    )
    return {item["Name"]: item["Type"] for item in response["Parameters"]}


def provision(name, value, directory):
    payload = directory / "parameter.json"
    payload.write_text(json.dumps({"Name": name, "Type": "SecureString", "Value": value}), encoding="ascii")
    try:
        aws("ssm", "put-parameter", "--cli-input-json", f"file://{payload}")
    finally:
        payload.unlink(missing_ok=True)
    print(f"Created {name}")


def openssl(program, directory, *args):
    result = subprocess.run([program, *args], cwd=directory, capture_output=True, check=False)
    if result.returncode:
        raise SystemExit(f"OpenSSL failed: {args[0]}")


def provision_tls(program, directory, existing):
    files = {"TLS_CA": "ca.pem", "TLS_CERTIFICATE": "leaf.pem", "TLS_KEY": "leaf.key"}
    if all(IDENTITY + name in existing for name in files):
        return
    if any(IDENTITY + name in existing for name in files):
        raise SystemExit("The existing pilot TLS parameter set is incomplete. Existing values were preserved.")
    openssl(
        program, directory, "req", "-new", "-x509", "-newkey", "rsa:2048", "-nodes",
        "-keyout", "ca.key", "-out", "ca.pem", "-subj", "/CN=HuellaMap HM-36 Pilot CA",
        "-days", "30", "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign",
    )
    openssl(
        program, directory, "req", "-new", "-newkey", "rsa:2048", "-nodes",
        "-keyout", "leaf.key", "-out", "leaf.csr", "-subj", f"/CN={HOSTNAME}",
    )
    (directory / "leaf.ext").write_text(
        f"subjectAltName=DNS:{HOSTNAME}\nbasicConstraints=critical,CA:FALSE\n"
        "keyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n",
        encoding="ascii",
    )
    openssl(
        program, directory, "x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem",
        "-CAkey", "ca.key", "-CAcreateserial", "-out", "leaf.pem", "-days", "30",
        "-sha256", "-extfile", "leaf.ext",
    )
    openssl(program, directory, "verify", "-CAfile", "ca.pem", "-verify_hostname", HOSTNAME, "leaf.pem")
    for name, filename in files.items():
        provision(IDENTITY + name, (directory / filename).read_text(encoding="ascii"), directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openssl", default="openssl", help="Path to trusted OpenSSL executable")
    args = parser.parse_args()
    if aws("sts", "get-caller-identity")["Account"] != ACCOUNT:
        raise SystemExit("Unexpected AWS account")
    expected = {
        IDENTITY: ("DB_PASSWORD", "ADMIN_PASSWORD"),
        REPORTS: ("DB_PASSWORD", "STORAGE_PASSWORD", "STORAGE_ENCRYPTION_KEY"),
    }
    known = {prefix: parameters(prefix) for prefix in expected}
    for prefix, names in expected.items():
        if prefix == IDENTITY:
            names += ("TLS_CA", "TLS_CERTIFICATE", "TLS_KEY")
        for name in names:
            if known[prefix].get(prefix + name, "SecureString") != "SecureString":
                raise SystemExit(f"Unexpected parameter type: {prefix}{name}")
    with tempfile.TemporaryDirectory(prefix="huellamap-hm36-qa-") as temporary:
        directory = Path(temporary)
        for prefix, names in expected.items():
            for name in names:
                if prefix + name not in known[prefix]:
                    provision(prefix + name, secrets.token_hex(32), directory)
        provision_tls(args.openssl, directory, known[IDENTITY])
    print("Pilot parameter metadata verified; existing values preserved.")


if __name__ == "__main__":
    main()
