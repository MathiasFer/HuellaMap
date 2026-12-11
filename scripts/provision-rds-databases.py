#!/usr/bin/env python3
"""Initialize and validate disposable RDS QA logical databases from a trusted VPC host."""

import argparse
import base64
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import socket
import subprocess
import tempfile
import urllib.request

ACCOUNT = "485209667102"
REGION = "us-east-1"
INSTANCE = "huellamap-qa-postgres"
PARAM_PREFIX = "/huellamap/qa/rds"
CA_URL = "https://truststore.pki.rds.amazonaws.com/us-east-1/us-east-1-bundle.pem"
PSQL_IMAGE = "docker.io/postgis/postgis@sha256:44126d872ac91993766c341e369c539e8196614321765d36a6f1bab0419a5fa5"
SERVICES = ("keycloak", "reports")


def aws(*args):
    result = subprocess.run(["aws", "--region", REGION, "--output", "json", *args],
                            capture_output=True, text=True, timeout=45, check=False)
    if result.returncode:
        raise SystemExit(f"AWS operation failed: {args[0]} {args[1]}")
    return json.loads(result.stdout)


def parameter(directory, path):
    metadata = aws("ssm", "describe-parameters", "--parameter-filters",
                   f"Key=Name,Option=Equals,Values={path}")["Parameters"]
    if not metadata:
        payload = directory / "ssm.json"
        payload.write_text(json.dumps({"Name": path, "Type": "SecureString",
                                       "Value": secrets.token_hex(32)}), encoding="ascii")
        try:
            aws("ssm", "put-parameter", "--cli-input-json", f"file://{payload}")
        finally:
            payload.unlink(missing_ok=True)
    elif metadata[0]["Type"] != "SecureString":
        raise SystemExit(f"Unexpected parameter type: {path}")
    value = aws("ssm", "get-parameter", "--name", path, "--with-decryption")["Parameter"]["Value"]
    if not re.fullmatch(r"[a-f0-9]{64}", value):
        raise SystemExit("This bootstrap accepts only its generated pilot passwords.")
    return value


def quote(value):
    return value.replace("\\", "\\\\").replace(":", "\\:")


def scram_verifier(password):
    salt = secrets.token_bytes(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("ascii"), salt, 4096)
    client_key = hmac.digest(salted, b"Client Key", "sha256")
    stored = hashlib.sha256(client_key).digest()
    server = hmac.digest(salted, b"Server Key", "sha256")
    salt, stored, server = (base64.b64encode(part).decode("ascii") for part in (salt, stored, server))
    return "SCRAM-SHA-256$4096:%s$%s:%s" % (salt, stored, server)

def sql(directory, hostname, username, password, db, query, expected=None,
        host_override=None, sslmode="verify-full", root_cert="rds.pem"):
    pgpass = directory / "pgpass"
    pgpass.write_text(f"{quote(host_override or hostname)}:5432:*:{quote(username)}:{quote(password)}\n",
                      encoding="ascii")
    pgpass.chmod(0o600)
    dsn = f"host={host_override or hostname} port=5432 dbname={db} user={username} connect_timeout=5"
    if host_override:
        dsn += f" hostaddr={socket.gethostbyname(hostname)}"
    result = subprocess.run(
        ["docker", "run", "--rm", "-i", "--network", "host", "--entrypoint", "psql",
         "-v", f"{directory}:/run/hm36:ro", "-e", "PGPASSFILE=/run/hm36/pgpass",
         "-e", f"PGSSLMODE={sslmode}", "-e", f"PGSSLROOTCERT=/run/hm36/{root_cert}",
         PSQL_IMAGE, "-XqAt", "-v", "ON_ERROR_STOP=1", dsn],
        input=query, text=True, capture_output=True, timeout=90, check=False,
    )
    if expected is None:
        if result.returncode:
            raise SystemExit(f"PostgreSQL operation failed for {db}; SQL and diagnostic content suppressed.")
        return result.stdout.strip()
    if result.returncode == 0 or expected not in result.stderr.lower():
        raise SystemExit(f"Expected rejection was not verified for {db}: {expected}")
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--purpose", choices=("pilot", "rehearsal", "cutover"), default="pilot")
    parser.add_argument("--confirm-cutover-target", action="store_true")
    args = parser.parse_args()
    if args.purpose == "cutover" and not args.confirm_cutover_target:
        parser.error("Creating the final RDS targets requires --confirm-cutover-target")
    if aws("sts", "get-caller-identity")["Account"] != ACCOUNT:
        raise SystemExit("Unexpected AWS account")
    info = aws("rds", "describe-db-instances", "--db-instance-identifier", INSTANCE)["DBInstances"][0]
    if info["PubliclyAccessible"] or not info["StorageEncrypted"] or info["DBInstanceStatus"] != "available":
        raise SystemExit("Expected private, encrypted, available RDS instance")
    hostname = info["Endpoint"]["Address"]
    if not re.fullmatch(r"[a-z0-9.-]+\.us-east-1\.rds\.amazonaws\.com", hostname):
        raise SystemExit("Unexpected RDS hostname")
    ref = info["MasterUserSecret"]["SecretArn"]
    admin = json.loads(aws("secretsmanager", "get-secret-value", "--secret-id", ref)["SecretString"])
    if admin["username"] != info["MasterUsername"]:
        raise SystemExit("Unexpected admin identity")
    with tempfile.TemporaryDirectory(prefix="hm36-rds-") as temp:
        directory = Path(temp)
        with urllib.request.urlopen(CA_URL, timeout=15) as response:
            ca = response.read(1_000_000)
        if b"-----BEGIN CERTIFICATE-----" not in ca:
            raise SystemExit("Unexpected AWS RDS CA bundle")
        (directory / "rds.pem").write_bytes(ca)
        run_admin = lambda db, query: sql(directory, hostname, admin["username"], admin["password"], db, query)
        run_admin("postgres", """
GRANT CONNECT ON DATABASE postgres TO CURRENT_USER;
REVOKE CONNECT ON DATABASE postgres, template1 FROM PUBLIC;
""")
        passwords = {}
        for service in SERVICES:
            db = service if args.purpose == "cutover" else f"{service}_{args.purpose}"
            password = parameter(directory, f"{PARAM_PREFIX}/{args.purpose}/{service}/DB_PASSWORD")
            passwords[db] = password
            verifier = scram_verifier(password)
            run_admin("postgres", f"""
SELECT pg_advisory_lock(360036);
SELECT 'CREATE ROLE {db} LOGIN PASSWORD ''{verifier}'' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{db}') \\gexec
GRANT {db} TO CURRENT_USER WITH SET TRUE;
SELECT 'CREATE DATABASE {db} OWNER {db}'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '{db}') \\gexec
REVOKE CONNECT ON DATABASE {db} FROM PUBLIC;
GRANT CONNECT ON DATABASE {db} TO {db};
""")
            if service == "reports":
                run_admin(db, "CREATE EXTENSION IF NOT EXISTS postgis;")
        for db, password in passwords.items():
            if sql(directory, hostname, db, password, db,
                   "SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid();") != "t":
                raise SystemExit("Expected verified TLS session")
            permissions = sql(directory, hostname, db, password, db,
                              "SELECT rolsuper OR rolcreatedb OR rolcreaterole FROM pg_roles WHERE rolname=current_user;")
            if permissions != "f":
                raise SystemExit("Application role has administrative privileges")
            peer = next(d for d in passwords if d != db)
            sql(directory, hostname, db, password, peer, "SELECT 1;", expected="permission denied for database")
            others = sql(
                directory, hostname, db, password, db,
                "SELECT count(*) FROM pg_database WHERE datallowconn AND datname <> current_database() "
                "AND has_database_privilege(current_user, datname, 'CONNECT');",
            )
            if others != "0":
                raise SystemExit(f"Unexpected CONNECT grant outside the assigned database: {db}")
            print(f"{db}: verified TLS and own database access; all other databases denied")
        db = "reports" if args.purpose == "cutover" else f"reports_{args.purpose}"
        check = sql(directory, hostname, db, passwords[db], db,
                    "SELECT extversion || ' / SRID ' || ST_SRID(ST_SetSRID(ST_MakePoint(-78.5,-0.2),4326)) FROM pg_extension WHERE extname='postgis';")
        if not check.endswith(" / SRID 4326"):
            raise SystemExit("PostGIS spatial check failed")
        print(f"{db}: PostGIS {check}")
        sql(directory, hostname, db, passwords[db], db, "SELECT 1;",
            expected="no encryption", sslmode="disable")
        sql(directory, hostname, db, passwords[db], db, "SELECT 1;",
            expected="does not match host name", host_override="wrong-rds-host.invalid")
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
             "-subj", "/CN=Untrusted HM36 Test CA", "-keyout", str(directory / "wrong.key"),
             "-out", str(directory / "wrong.pem")],
            capture_output=True, check=True, timeout=15,
        )
        sql(directory, hostname, db, passwords[db], db, "SELECT 1;",
            expected="certificate verify failed", root_cert="wrong.pem")
        print("Cleartext, wrong hostname and untrusted CA were rejected.")


if __name__ == "__main__":
    main()
