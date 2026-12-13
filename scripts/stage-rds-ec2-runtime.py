#!/usr/bin/env python3
"""Stage a service-specific RDS Compose override for the QA EC2 application."""

import argparse
import json
import os
from pathlib import Path
import re
import runpy
import ssl
import tempfile
import time
import urllib.request

RDS = runpy.run_path(str(Path(__file__).with_name("provision-rds-databases.py")))
SERVICES = {
    "identity-service": ("keycloak", "KC_DB_URL", "KC_DB_USERNAME", "KC_DB_PASSWORD",
                         "KC_DB_POOL_MAX_SIZE", "10"),
    "reports-service": ("reports", "REPORTS_DB_URL", "REPORTS_DB_USER", "REPORTS_DB_PASSWORD",
                        "DB_POOL_SIZE", "8"),
}


def atomic_write(path, value, mode):
    descriptor, temp = tempfile.mkstemp(dir=path.parent)
    try:
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--service", required=True, choices=SERVICES)
    parser.add_argument("--purpose", required=True, choices=("pilot", "rehearsal", "cutover"))
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    aws = RDS["aws"]
    if os.geteuid() != 0 or aws("sts", "get-caller-identity")["Account"] != "485209667102":
        raise SystemExit("An authorized QA root operator is required")
    if not args.output_dir.is_absolute() or args.output_dir.is_symlink():
        raise SystemExit("Use an absolute, non-symlink staging directory")
    args.output_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if args.output_dir.stat().st_mode & 0o077 or args.output_dir.stat().st_uid != 0:
        raise SystemExit("RDS runtime staging directory must be private and root-owned")

    db = aws("rds", "describe-db-instances", "--db-instance-identifier",
             "huellamap-qa-postgres")["DBInstances"][0]
    host = db["Endpoint"]["Address"]
    if (db["PubliclyAccessible"] or not db["StorageEncrypted"] or db["DBInstanceStatus"] != "available"
            or not re.fullmatch(r"[a-z0-9.-]+\.us-east-1\.rds\.amazonaws\.com", host)):
        raise SystemExit("Expected the available private encrypted QA RDS endpoint")
    database, url_key, user_key, password_key, pool_key, pool_size = SERVICES[args.service]
    role = database if args.purpose == "cutover" else f"{database}_{args.purpose}"
    ref = f"/huellamap/qa/rds/{args.purpose}/{database}/DB_PASSWORD"
    value = aws("ssm", "get-parameter", "--name", ref, "--with-decryption")["Parameter"]
    password = value["Value"]
    if value["Type"] != "SecureString" or not re.fullmatch(r"[a-f0-9]{64}", password):
        raise SystemExit("Expected the isolated provisioner's SecureString")
    stem = f"{args.purpose}-{args.service}"
    ca_file = args.output_dir / f"{stem}.pem"
    with urllib.request.urlopen(RDS["CA_URL"], timeout=15) as response:
        ca = response.read(1_000_000)
    ssl.create_default_context(cadata=ca.decode("ascii"))
    with tempfile.TemporaryDirectory(prefix="hm36-rds-readiness-") as temp:
        directory = Path(temp)
        (directory / "rds.pem").write_bytes(ca)
        for attempt in range(3):
            try:
                status = RDS["sql"](directory, host, role, password, role,
                                    "SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid();")
            except SystemExit:
                status = ""
            if status == "t":
                break
            if attempt < 2:
                time.sleep(3 * (attempt + 1))
        else:
            raise SystemExit("RDS preflight failed after three verified TLS attempts")
    atomic_write(ca_file, ca, 0o644)
    ca_container = "/run/huellamap/rds-ca.pem"
    env_prefix = "HM36_RDS_" + re.sub(r"[^A-Z0-9]+", "_", args.service.upper())
    override = {
        "services": {
            args.service: {
                "environment": {
                    url_key: (f"jdbc:postgresql://{host}:5432/{role}"
                              f"?sslmode=verify-full&sslrootcert={ca_container}&connectTimeout=5"),
                    user_key: role,
                    password_key: f"${{{env_prefix}_DB_PASSWORD:?pass the service-specific SecureString to Compose}}",
                    pool_key: pool_size,
                },
                "volumes": [{
                    "type": "bind",
                    "source": f"${{{env_prefix}_CA_FILE:?stage the RDS CA bundle}}",
                    "target": ca_container,
                    "read_only": True,
                }],
            },
        },
    }
    sibling = next(service for service in SERVICES if service != args.service)
    _, sibling_url, sibling_user, sibling_password, _, _ = SERVICES[sibling]
    override["services"][args.service]["environment"].update({
        sibling_url: "", sibling_user: "", sibling_password: "",
    })
    if args.service == "reports-service" and args.purpose == "cutover":
        override["services"][args.service]["environment"].update({
            "SPRING_FLYWAY_ENABLED": "false",
            "N8N_ENABLED": "false",
            "HUELLAMAP_EVENTS_ENABLED": "false",
        })
    atomic_write(args.output_dir / f"{stem}.json", (json.dumps(override, indent=2) + "\n").encode(), 0o600)
    print(f"Prepared {args.service} ({args.purpose}); TLS readiness passed. No service was restarted.")


if __name__ == "__main__":
    main()
