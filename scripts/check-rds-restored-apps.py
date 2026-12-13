#!/usr/bin/env python3
"""Check restored QA application data from an authorized EC2 host over private loopback."""

import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import tempfile
import time
import urllib.request

RDS = runpy.run_path(str(Path(__file__).with_name("provision-rds-databases.py")))
ISSUER = "https://qa.huellamap.dynv6.net/auth/realms/huellamap"
QA_PROJECT = "huellamap-qa-app"
ARCHIVED_DB = {"identity-service": "keycloak_rehearsal", "reports-service": "reports_rehearsal"}


def docker(*args, env=None):
    result = subprocess.run(["docker", *args], env=env, capture_output=True,
                            text=True, timeout=90, check=False)
    if result.returncode:
        raise SystemExit(f"Docker operation failed: {args[0]}. Output suppressed.")
    return result.stdout.strip()


def image(service):
    container = docker("ps", "-q", "--filter", f"label=com.docker.compose.project={QA_PROJECT}",
                       "--filter", f"label=com.docker.compose.service={service}")
    if not re.fullmatch(r"[0-9a-f]{12,64}", container):
        raise SystemExit(f"Expected exactly one active container for {service}")
    ref = docker("inspect", "--format", "{{.Config.Image}}", container)
    if not re.fullmatch(r"485209667102\.dkr\.ecr\.us-east-1\.amazonaws\.com/huellamap/"
                        + service + r"@sha256:[0-9a-f]{64}", ref):
        raise SystemExit(f"Unexpected active image for {service}")
    return ref


def fetch(url, forwarded=False):
    headers = {}
    if forwarded:
        headers = {"X-Forwarded-Host": "qa.huellamap.dynv6.net",
                   "X-Forwarded-Proto": "https", "X-Forwarded-Port": "443"}
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=5) as response:
        return json.load(response)


def wait(url, forwarded=False):
    for _ in range(90):
        try:
            return fetch(url, forwarded)
        except (OSError, ValueError):
            time.sleep(2)
    raise SystemExit("Private rehearsal endpoint did not become ready")


def launch(name, ref, directory, settings, extra=()):
    args = ["run", "--rm", "-d", "--name", name, "--network", "host",
            "--label", "huellamap.purpose=rds-rehearsal",
            "--mount", f"type=bind,src={directory / 'rds.pem'},dst=/run/hm36-rds.pem,readonly"]
    for key in settings:
        args.extend(("--env", key))
    docker(*args, ref, *extra, env={**os.environ, **settings})


def main():
    aws = RDS["aws"]
    if aws("sts", "get-caller-identity")["Account"] != "485209667102":
        raise SystemExit("Unexpected account")
    db = aws("rds", "describe-db-instances", "--db-instance-identifier",
             "huellamap-qa-postgres")["DBInstances"][0]
    if db["PubliclyAccessible"] or db["DBInstanceStatus"] != "available" or not db["StorageEncrypted"]:
        raise SystemExit("Unexpected RDS target")
    host = db["Endpoint"]["Address"]
    if not re.fullmatch(r"[a-z0-9.-]+\.us-east-1\.rds\.amazonaws\.com", host):
        raise SystemExit("Unexpected RDS endpoint")
    created = []
    with tempfile.TemporaryDirectory(prefix="hm36-rehearsal-app-") as tmp:
        directory = Path(tmp)
        with urllib.request.urlopen(RDS["CA_URL"], timeout=15) as response:
            (directory / "rds.pem").write_bytes(response.read(1_000_000))
        try:
            for service, database in ARCHIVED_DB.items():
                identity = service == "identity-service"
                short_name = "keycloak" if identity else "reports"
                secret = aws("ssm", "get-parameter", "--name",
                             f"/huellamap/qa/rds/rehearsal/{short_name}/DB_PASSWORD",
                             "--with-decryption")["Parameter"]["Value"]
                dsn = (f"jdbc:postgresql://{host}:5432/{database}"
                       "?sslmode=verify-full&sslrootcert=/run/hm36-rds.pem&connectTimeout=5")
                if identity:
                    settings = {
                        "KC_DB_URL": dsn, "KC_DB_USERNAME": database, "KC_DB_PASSWORD": secret,
                        "KC_HTTP_HOST": "127.0.0.1", "KC_HTTP_PORT": "28081",
                        "KC_HTTP_MANAGEMENT_PORT": "29001", "KC_HOSTNAME": "https://qa.huellamap.dynv6.net/auth",
                        "KC_HOSTNAME_STRICT": "true", "KC_CACHE": "local", "KC_DB_POOL_MAX_SIZE": "10",
                    }
                    extra = ("start", "--optimized")
                else:
                    settings = {
                        "REPORTS_DB_URL": dsn + "&options=-c%20default_transaction_read_only%3Don",
                        "REPORTS_DB_USER": database, "REPORTS_DB_PASSWORD": secret, "DB_POOL_SIZE": "8",
                        "SERVER_ADDRESS": "127.0.0.1", "PORT": "28082", "OIDC_ISSUER_URI": ISSUER,
                        "OIDC_JWKS_URI": "http://127.0.0.1:28081/auth/realms/huellamap/protocol/openid-connect/certs",
                        "GROQ_ENABLED": "false", "N8N_ENABLED": "false", "GEOCODING_ENABLED": "false",
                        "HUELLAMAP_EVENTS_ENABLED": "false", "KAFKA_BOOTSTRAP_SERVERS": "127.0.0.1:1",
                        "SPRING_FLYWAY_ENABLED": "false", "S3_ENDPOINT": "http://127.0.0.1:1",
                        "S3_SIGNING_ENDPOINT": "http://127.0.0.1:1", "AWS_EC2_METADATA_DISABLED": "true",
                    }
                    extra = ()
                name = f"hm36-rds-rehearsal-{short_name}"
                launch(name, image(service), directory, settings, extra)
                created.append(name)
                if identity:
                    local = "http://127.0.0.1:28081/auth/realms/huellamap"
                    discovery = wait(local + "/.well-known/openid-configuration", forwarded=True)
                    public = fetch(ISSUER + "/.well-known/openid-configuration")
                    for key in ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri", "end_session_endpoint"):
                        if discovery.get(key) != public.get(key):
                            raise SystemExit(f"Restored Keycloak discovery differs at {key}")
                    keys = fetch(local + "/protocol/openid-connect/certs", forwarded=True)["keys"]
                    live = fetch(public["jwks_uri"])["keys"]
                    if sorted(keys, key=lambda k: k["kid"]) != sorted(live, key=lambda k: k["kid"]):
                        raise SystemExit("Restored and live JWKS differ")
                    print("Identity: active ECR digest started privately; canonical discovery and JWKS match.", flush=True)
                else:
                    local = "http://127.0.0.1:28082"
                    reports = wait(local + "/api/reports?page=0&size=20")
                    if not isinstance(reports, list):
                        raise SystemExit("Unexpected Reports list response")
                    for report in reports:
                        if not re.fullmatch(r"[0-9a-f-]{36}", report["id"]):
                            raise SystemExit("Unexpected report identifier format")
                        result = fetch(local + "/api/reports/" + report["id"])
                        if result["id"] != report["id"]:
                            raise SystemExit("Restored report identifier changed")
                    print(f"Reports: active digest read and verified {len(reports)} public report identifiers from RDS.", flush=True)
        finally:
            for name in reversed(created):
                docker("stop", "-t", "10", name)


if __name__ == "__main__":
    main()
