#!/usr/bin/env python3
"""Publish or remove a durable, service-specific RDS activation marker for QA.

Run on a trusted QA operator host with AWS CLI credentials for account
485209667102. The marker lives in SSM Parameter Store and is consumed by
deploy-services.sh on every release and replacement-host boot. It contains no
secret values: only the reviewed Compose override, the SecureString reference,
and the pinned RDS CA trust-store fingerprint.
"""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

ACCOUNT = "485209667102"
REGION = "us-east-1"
INSTANCE = "huellamap-qa-postgres"
PARAM_PREFIX = "/huellamap/qa/rds"
CA_URL = "https://truststore.pki.rds.amazonaws.com/us-east-1/us-east-1-bundle.pem"
SERVICES = {"identity-service": "keycloak", "reports-service": "reports"}
PURPOSES = ("pilot", "cutover")


def aws(*args):
    command = ["aws", "--region", REGION, "--output", "json", *args]
    result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    if result.returncode:
        raise SystemExit(f"AWS operation failed: {args[0]} {args[1]}")
    return json.loads(result.stdout)


def aws_mutation(*args):
    command = ["aws", "--region", REGION, "--output", "json", *args]
    result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    if result.returncode:
        raise SystemExit(f"AWS mutation failed: {args[0]} {args[1]}")
    return result.stdout


def validate_rds():
    info = aws("rds", "describe-db-instances", "--db-instance-identifier", INSTANCE)["DBInstances"][0]
    host = info["Endpoint"]["Address"]
    if (info["PubliclyAccessible"] or not info["StorageEncrypted"]
            or info["DBInstanceStatus"] != "available"
            or not re.fullmatch(r"[a-z0-9.-]+\.us-east-1\.rds\.amazonaws\.com", host)):
        raise SystemExit("Expected the available private encrypted QA RDS instance.")
    return info


def password_parameter(purpose, database):
    return f"{PARAM_PREFIX}/{purpose}/{database}/DB_PASSWORD"


def validate_override(service, purpose, override, ca_sha256):
    database = SERVICES[service]
    role = database if purpose == "cutover" else f"{database}_{purpose}"
    if not isinstance(override, dict) or set(override) != {"services"}:
        raise SystemExit("The staged override must contain only a services block.")
    services = override["services"]
    if not isinstance(services, dict) or set(services) != {service}:
        raise SystemExit("The staged override must target exactly the requested service.")
    block = services[service]
    environment = block.get("environment") if isinstance(block, dict) else None
    if not isinstance(environment, dict):
        raise SystemExit("The staged override is missing its service environment.")
    url_key, user_key, password_key = (
        ("KC_DB_URL", "KC_DB_USERNAME", "KC_DB_PASSWORD")
        if service == "identity-service"
        else ("REPORTS_DB_URL", "REPORTS_DB_USER", "REPORTS_DB_PASSWORD")
    )
    url = environment.get(url_key, "")
    if not isinstance(url, str) or not url.startswith("jdbc:postgresql://") \
            or not url.split("?", 1)[0].endswith("/" + role):
        raise SystemExit("The staged RDS URL does not target the requested purpose and service.")
    if "sslmode=verify-full" not in url or "sslrootcert=" not in url:
        raise SystemExit("The staged RDS URL must require verified TLS.")
    if environment.get(user_key) != role:
        raise SystemExit("The staged RDS user does not match the requested purpose and service.")
    if not isinstance(ca_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", ca_sha256):
        raise SystemExit("The staged RDS CA fingerprint is malformed.")
    expected_prefix = "HM36_RDS_" + re.sub(r"[^A-Z0-9]+", "_", service.upper())
    if environment.get(password_key) != f"${{{expected_prefix}_DB_PASSWORD:?pass the service-specific SecureString to Compose}}":
        raise SystemExit("The staged override does not use the service-specific password placeholder.")
    volumes = block.get("volumes")
    expected_ca = f"${{{expected_prefix}_CA_FILE:?stage the RDS CA bundle}}"
    if not isinstance(volumes, list) or not any(
        isinstance(volume, dict) and volume.get("source") == expected_ca for volume in volumes
    ):
        raise SystemExit("The staged override does not use the service-specific CA placeholder.")
    if purpose == "cutover" and service == "reports-service":
        for key in ("SPRING_FLYWAY_ENABLED", "N8N_ENABLED", "HUELLAMAP_EVENTS_ENABLED"):
            if environment.get(key) != "false":
                raise SystemExit("The Reports cutover override must keep migration and events suspended.")


def status(service):
    path = f"{PARAM_PREFIX}/activation/{service}"
    metadata = aws("ssm", "describe-parameters", "--parameter-filters",
                   f"Key=Name,Option=Equals,Values={path}")["Parameters"]
    if not metadata:
        print(f"{service}: not activated")
        return
    value = aws("ssm", "get-parameter", "--name", path)["Parameter"]["Value"]
    document = json.loads(value)
    print(f"{service}: activated purpose={document.get('purpose')} database={document.get('database')}")


def activate(args):
    service = args.service
    purpose = args.purpose
    database = SERVICES[service]
    if not args.confirm:
        raise SystemExit("Activation requires --confirm-activate after operational approval.")
    if aws("sts", "get-caller-identity")["Account"] != ACCOUNT:
        raise SystemExit("Unexpected AWS account.")
    validate_rds()
    reference = password_parameter(purpose, database)
    metadata = aws("ssm", "describe-parameters", "--parameter-filters",
                   f"Key=Name,Option=Equals,Values={reference}")["Parameters"]
    if len(metadata) != 1 or metadata[0]["Type"] != "SecureString":
        raise SystemExit(f"Expected the provisioned SecureString {reference}.")

    runtime_dir = args.runtime_dir
    if not runtime_dir.is_absolute() or runtime_dir.is_symlink():
        raise SystemExit("Use an absolute, non-symlink runtime directory.")
    override_file = runtime_dir / f"{purpose}-{service}.json"
    ca_file = runtime_dir / f"{purpose}-{service}.pem"
    if not override_file.is_file() or not ca_file.is_file():
        raise SystemExit("Stage the service override and CA bundle before activating.")
    ca = ca_file.read_bytes()
    if b"-----BEGIN CERTIFICATE-----" not in ca:
        raise SystemExit("The staged CA bundle is not a PEM certificate bundle.")
    ca_sha256 = hashlib.sha256(ca).hexdigest()
    override = json.loads(override_file.read_text(encoding="utf-8"))
    validate_override(service, purpose, override, ca_sha256)

    document = {
        "schema": 1,
        "service": service,
        "purpose": purpose,
        "database": database,
        "password_parameter": reference,
        "ca_url": CA_URL,
        "ca_sha256": ca_sha256,
        "override": override,
    }
    with tempfile.TemporaryDirectory(prefix="hm36-activation-") as temp:
        payload = Path(temp) / "activation-input.json"
        payload.write_text(json.dumps({
            "Name": f"{PARAM_PREFIX}/activation/{service}",
            "Type": "String",
            "Value": json.dumps(document, indent=2) + "\n",
        }), encoding="utf-8")
        aws_mutation("ssm", "put-parameter", "--overwrite",
                     "--cli-input-json", f"file://{payload}")
    print(f"{service}: activation published for purpose={purpose}. No service was restarted.")


def deactivate(args):
    service = args.service
    if not args.confirm:
        raise SystemExit("Deactivation requires --confirm-deactivate after operational approval.")
    if aws("sts", "get-caller-identity")["Account"] != ACCOUNT:
        raise SystemExit("Unexpected AWS account.")
    path = f"{PARAM_PREFIX}/activation/{service}"
    if not aws("ssm", "describe-parameters", "--parameter-filters",
               f"Key=Name,Option=Equals,Values={path}")["Parameters"]:
        print(f"{service}: already not activated")
        return
    aws_mutation("ssm", "delete-parameter", "--name", path)
    print(f"{service}: activation removed. No service was restarted.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--service", required=True, choices=tuple(SERVICES))
    parser.add_argument("--purpose", choices=tuple(PURPOSES), default="cutover")
    parser.add_argument("--runtime-dir", type=Path, default=Path("/etc/huellamap/rds-runtime"))
    parser.add_argument("--action", choices=("status", "activate", "deactivate"), default="status")
    parser.add_argument("--confirm-activate", dest="confirm", action="store_true")
    parser.add_argument("--confirm-deactivate", dest="confirm", action="store_true")
    args = parser.parse_args()
    if args.action == "activate":
        activate(args)
    elif args.action == "deactivate":
        deactivate(args)
    else:
        status(args.service)


if __name__ == "__main__":
    main()
