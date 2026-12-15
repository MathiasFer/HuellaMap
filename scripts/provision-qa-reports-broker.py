"""Provision the approved QA broker pair and perform read-only STS namespace checks."""

import argparse
import base64
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import secrets
import subprocess
import tempfile

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

ACCOUNT = "485209667102"
REGION = "us-east-1"
BUCKET = f"huellamap-reports-qa-{ACCOUNT}"
ROOT = Path(__file__).resolve().parents[1]
PREFIX = "/huellamap/qa/reports-service"
PEER = "urn:huellamap:reports:storage-pilot"


def aws(*arguments):
    result = subprocess.run(
        ["aws", *arguments, "--profile", "huellamap-qa", "--region", REGION, "--output", "json"],
        capture_output=True, text=True, timeout=90,
    )
    if result.returncode:
        # Do not emit operation inputs. AWS may echo SecureString payloads on errors.
        code = re.search(r"\(([A-Za-z0-9_]+)\) when calling", result.stderr)
        raise RuntimeError(f"{arguments[0]} {arguments[1]}: {code.group(1) if code else 'CLI failure'}")
    return json.loads(result.stdout) if result.stdout.strip() else None


def submit(service, operation, payload):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False) as stream:
        filename = Path(stream.name)
        json.dump(payload, stream)
    try:
        return aws(service, operation, "--cli-input-json", f"file://{filename}")
    finally:
        filename.unlink()


def put(name, value):
    submit("ssm", "put-parameter", {
        "Name": name, "Value": value, "Type": "SecureString", "Overwrite": False,
        "Tier": "Advanced" if len(value.encode()) > 4096 else "Standard",
    })
    print(f"Created {name}", flush=True)


def issue(label, authority=None, san=None, usage=None, days=7):
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, label)])
    builder = (x509.CertificateBuilder().subject_name(name)
               .issuer_name(authority[0].subject if authority else name)
               .public_key(key.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=days))
               .add_extension(x509.BasicConstraints(ca=authority is None, path_length=0 if not authority else None), True))
    if san is not None:
        builder = builder.add_extension(x509.SubjectAlternativeName([san]), False)
        builder = builder.add_extension(x509.ExtendedKeyUsage([usage]), False)
    cert = builder.sign(authority[1] if authority else key, hashes.SHA256())
    return cert, key


def certificate(cert):
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def private_key(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


def embed(contents, destination):
    encoded = base64.b64encode(contents).decode()
    return f"printf %s '{encoded}' | base64 -d > '{destination}'"


def bootstrap(address, parameter, object_key):
    commands = ["""set -euo pipefail
umask 077
getent group hm36-storage >/dev/null || groupadd --system hm36-storage
for identity in hm36-storage hm36-storage-cred hm36-storage-issuer; do
  id "$identity" >/dev/null 2>&1 || useradd --system -g hm36-storage "$identity"
done
install -d -m 0755 /opt/hm36-storage
install -d -m 0750 -g hm36-storage /etc/hm36-storage /etc/hm36-storage/tls-v1
install -d -m 0700 -o hm36-storage-issuer /etc/hm36-storage-issuer
umask 022
python3 -m venv /opt/hm36-storage/venv
/opt/hm36-storage/venv/bin/pip -q install boto3 cryptography==46.0.3
umask 077"""]
    for path in sorted((ROOT / "infrastructure/storage-broker").iterdir()):
        if path.suffix in {".py", ".service"}:
            folder = "/etc/systemd/system" if path.suffix == ".service" else "/opt/hm36-storage"
            commands.append(embed(path.read_bytes().replace(b"\r\n", b"\n"), f"{folder}/{path.name}"))
    commands.append(f"""chmod 644 /opt/hm36-storage/*.py
aws ssm get-parameter --region {REGION} --with-decryption --name '{parameter}' --query Parameter.Value --output text |
python3 -c 'import sys,json,pathlib; v=json.load(sys.stdin); [(pathlib.Path("/etc/hm36-storage/tls-v1")/n).write_text(v[n]) for n in ("server.crt","server.key","clients-ca.crt")]; [(pathlib.Path("/etc/hm36-storage-issuer")/n).write_text(v[n]) for n in ("renewal-ca.crt","renewal-ca.key")]'
chgrp hm36-storage /etc/hm36-storage/tls-v1/*
chmod 640 /etc/hm36-storage/tls-v1/*
chown hm36-storage-issuer /etc/hm36-storage-issuer/renewal-ca.*
ln -sfn tls-v1 /etc/hm36-storage/tls-current
printf '%s\n' 'STORAGE_BIND_ADDRESS={address}' 'STORAGE_BUCKET={BUCKET}' STORAGE_ROLE_ARN=arn:aws:iam::{ACCOUNT}:role/LabRole AWS_REGION={REGION} REPORTS_CSR_RENEWAL_ENABLED=true > /etc/hm36-storage/broker.env
printf '%s\n' REPORTS_RENEWAL_CA=/etc/hm36-storage-issuer/renewal-ca.crt REPORTS_RENEWAL_CA_KEY=/etc/hm36-storage-issuer/renewal-ca.key REPORTS_RENEWAL_BROKER_UID="$(id -u hm36-storage)" > /etc/hm36-storage-issuer/issuer.env
systemctl daemon-reload
systemctl add-wants multi-user.target hm36-storage-credentials.service hm36-storage-issuer.service
systemctl start hm36-storage-credentials hm36-storage-issuer
for retry in $(seq 1 20); do
  test ! -s /run/hm36-storage-credentials/session.json || break
  sleep 2
done
test -s /run/hm36-storage-credentials/session.json
systemctl add-wants multi-user.target hm36-storage-broker.service
systemctl start hm36-storage-broker
/opt/hm36-storage/venv/bin/python - <<'PY'
import json
from pathlib import Path
import boto3
from botocore.exceptions import ClientError
session = json.loads(Path("/run/hm36-storage-credentials/session.json").read_text())
aws = boto3.Session(aws_access_key_id=session["AccessKeyId"],
                    aws_secret_access_key=session["SecretAccessKey"],
                    aws_session_token=session["SessionToken"], region_name="{REGION}")
s3 = aws.client("s3")
result = s3.head_object(Bucket="{BUCKET}", Key="{object_key}", ExpectedBucketOwner="{ACCOUNT}")
assert result["ContentLength"] > 0
print("SCOPED_HEAD_OK")
for label, operation in [
    ("outside_prefix", lambda: s3.head_object(Bucket="{BUCKET}", Key="hm36-denied/verification")),
    ("list_bucket", lambda: s3.list_objects_v2(Bucket="{BUCKET}", MaxKeys=1)),
    ("unrelated_service", lambda: aws.client("ec2").describe_availability_zones()),
]:
    try:
        operation()
    except ClientError as error:
        assert error.response["Error"]["Code"] in {{"403", "AccessDenied", "AccessDeniedException", "UnauthorizedOperation"}}
        print("DENIED_" + label)
    else:
        raise AssertionError("Unexpected scoped permission " + label)
PY""")
    return commands


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("nlb_dns")
    args = parser.parse_args()
    if not re.fullmatch(r"huellamap-qa-reports-broker-[0-9a-f]+\.elb\.us-east-1\.amazonaws\.com", args.nlb_dns):
        parser.error("the canonical QA NLB DNS name is required")
    if aws("sts", "get-caller-identity")["Account"] != ACCOUNT:
        raise RuntimeError("Unexpected account")
    nodes = [
        node for reservation in aws("ec2", "describe-instances", "--filters", "Name=tag:Name,Values=huellamap-qa-reports-broker-a,huellamap-qa-reports-broker-b", "Name=instance-state-name,Values=running")["Reservations"]
        for node in reservation["Instances"]
    ]
    if len(nodes) != 2 or len({node["Placement"]["AvailabilityZone"] for node in nodes}) != 2:
        raise RuntimeError("Expected two dedicated live broker hosts in separate AZs")
    objects = aws("s3api", "list-objects-v2", "--bucket", BUCKET, "--prefix", "report-images/",
                  "--max-keys", "1", "--expected-bucket-owner", ACCOUNT)["Contents"]
    object_key = objects[0]["Key"]
    if not re.fullmatch(r"report-images/[0-9a-f-]{36}", object_key):
        raise RuntimeError("Unexpected object key format")
    server_ca = issue("HuellaMap QA storage server CA", days=90)
    bootstrap_ca = issue("HuellaMap QA storage bootstrap CA", days=90)
    renewal_ca = issue("HuellaMap QA storage renewal CA", days=90)
    client, key = issue("HuellaMap QA Reports bootstrap", bootstrap_ca,
                        x509.UniformResourceIdentifier(PEER), ExtendedKeyUsageOID.CLIENT_AUTH)
    password = secrets.token_hex(24)
    identity = pkcs12.serialize_key_and_certificates(
        b"reports", key, client, [bootstrap_ca[0]], serialization.BestAvailableEncryption(password.encode()))
    for name, value in {
        "BROKER_CLIENT_P12": base64.b64encode(identity).decode(),
        "BROKER_STORE_PASSWORD": password,
        "BROKER_SERVER_CA": certificate(server_ca[0]),
        "BROKER_RENEWAL_CA": certificate(renewal_ca[0]),
    }.items():
        put(f"{PREFIX}/ecs/{name}", value)
    for node in sorted(nodes, key=lambda item: item["Placement"]["AvailabilityZone"]):
        name = next(tag["Value"] for tag in node["Tags"] if tag["Key"] == "Name")
        leaf, server_key = issue("HuellaMap QA storage " + name[-1], server_ca,
                                 x509.DNSName(args.nlb_dns), ExtendedKeyUsageOID.SERVER_AUTH, days=30)
        parameter = f"{PREFIX}/broker/{name[-1]}/TLS_BUNDLE"
        put(parameter, json.dumps({
            "server.crt": certificate(leaf),
            "server.key": private_key(server_key),
            "clients-ca.crt": certificate(bootstrap_ca[0]) + certificate(renewal_ca[0]),
            "renewal-ca.crt": certificate(renewal_ca[0]),
            "renewal-ca.key": private_key(renewal_ca[1]),
        }))
        command = submit("ssm", "send-command", {
            "InstanceIds": [node["InstanceId"]], "DocumentName": "AWS-RunShellScript",
            "Comment": "HM36 canonical QA storage broker bootstrap and read-only STS check",
            "Parameters": {"commands": bootstrap(node["PrivateIpAddress"], parameter, object_key)},
        })
        print(node["InstanceId"], command["Command"]["CommandId"], flush=True)


if __name__ == "__main__":
    main()
