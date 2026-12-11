#!/usr/bin/env python3
"""Authenticated E2E against the restored QA application databases.

Starts the active Identity and Reports images against the isolated
*_rehearsal databases on host loopback. The restored Keycloak uses a loopback
issuer so Authorization Code + PKCE can run without the canonical public
hostname. Reports runs read-only: owner reads and non-owner authorization
rejection are verified without writing restored rows.

Authorized QA test accounts are supplied through QA_E2E_USER_A_* and
QA_E2E_USER_B_*. Tokens, passwords and report contents are never logged.
"""

import http.server
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

os.environ.setdefault("IDENTITY_CLIENT_ID", "huellamap-web")
os.environ.setdefault("IDENTITY_REDIRECT_URI", "http://localhost:5173/oidc/callback")
os.environ.setdefault("IDENTITY_FORWARD_HEADERS", "false")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "identity"))
import test_oidc_integration as oidc  # noqa: E402

RDS = runpy.run_path(str(Path(__file__).with_name("provision-rds-databases.py")))
ISSUER = "http://127.0.0.1:28081/auth/realms/huellamap"
IDENTITY_DB = "keycloak_rehearsal"
REPORTS_DB = "reports_rehearsal"
REPORT_ID = re.compile(r"[0-9a-f-]{36}")


def docker(*args, env=None):
    result = subprocess.run(["docker", *args], env=env, capture_output=True,
                            text=True, timeout=120, check=False)
    if result.returncode:
        raise SystemExit(f"Docker operation failed: {args[0]}. Output suppressed.")
    return result.stdout.strip()


def image(service):
    ref = os.environ.get("HM36_REHEARSAL_" + service.split("-")[0].upper() + "_IMAGE")
    if not ref:
        container = docker("ps", "-q", "--filter", "label=com.docker.compose.project=huellamap-qa-app",
                           "--filter", f"label=com.docker.compose.service={service}")
        if not re.fullmatch(r"[0-9a-f]{12,64}", container):
            raise SystemExit(f"Expected exactly one active container for {service}")
        ref = docker("inspect", "--format", "{{.Config.Image}}", container)
    if not re.fullmatch(r"485209667102\.dkr\.ecr\.us-east-1\.amazonaws\.com/huellamap/"
                        + service + r"@sha256:[0-9a-f]{64}", ref):
        raise SystemExit(f"Unexpected active image for {service}")
    return ref


def get_json(url, token=None, method="GET", value=None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = None
    if value is not None:
        body = json.dumps(value).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = response.read()
            return response.status, json.loads(payload) if payload else None
    except urllib.error.HTTPError as error:
        payload = error.read()
        try:
            decoded = json.loads(payload) if payload else None
        except ValueError:
            decoded = None
        return error.code, decoded


def wait(url):
    for _ in range(120):
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                if response.status < 500:
                    return
        except (OSError, ValueError):
            pass
        time.sleep(2)
    raise SystemExit(f"Restored endpoint did not become ready: {url}")


def launch(name, ref, directory, settings, extra=()):
    args = ["run", "--rm", "-d", "--name", name, "--network", "host",
            "--label", "huellamap.purpose=rds-authenticated",
            "--mount", f"type=bind,src={directory / 'rds.pem'},dst=/run/hm36-rds.pem,readonly"]
    for key in settings:
        args.extend(("--env", key))
    docker(*args, ref, *extra, env={**os.environ, **settings})


def accounts():
    names = ("QA_E2E_USER_A_USERNAME", "QA_E2E_USER_A_PASSWORD",
             "QA_E2E_USER_B_USERNAME", "QA_E2E_USER_B_PASSWORD")
    values = {name: os.environ.get(name, "") for name in names}
    if any(not value for value in values.values()):
        raise SystemExit("Authorized QA E2E accounts are not configured; refusing an unauthenticated gate.")
    if values["QA_E2E_USER_A_USERNAME"] == values["QA_E2E_USER_B_USERNAME"]:
        raise SystemExit("The two authorized QA E2E users must be distinct.")
    return (
        (values["QA_E2E_USER_A_USERNAME"], values["QA_E2E_USER_A_PASSWORD"]),
        (values["QA_E2E_USER_B_USERNAME"], values["QA_E2E_USER_B_PASSWORD"]),
    )


def report_ids(listing):
    return {item["id"] for item in listing if isinstance(item, dict) and REPORT_ID.fullmatch(item.get("id", ""))}


def main():
    credentials = accounts()
    aws = RDS["aws"]
    if aws("sts", "get-caller-identity")["Account"] != "485209667102":
        raise SystemExit("Unexpected AWS account")
    db = aws("rds", "describe-db-instances", "--db-instance-identifier",
             "huellamap-qa-postgres")["DBInstances"][0]
    if db["PubliclyAccessible"] or db["DBInstanceStatus"] != "available" or not db["StorageEncrypted"]:
        raise SystemExit("Unexpected RDS target")
    host = db["Endpoint"]["Address"]
    if not re.fullmatch(r"[a-z0-9.-]+\.us-east-1\.rds\.amazonaws\.com", host):
        raise SystemExit("Unexpected RDS endpoint")
    created = []
    callback = None
    callback_thread = None
    with tempfile.TemporaryDirectory(prefix="hm36-rds-auth-e2e-") as temp:
        directory = Path(temp)
        with urllib.request.urlopen(RDS["CA_URL"], timeout=15) as response:
            (directory / "rds.pem").write_bytes(response.read(1_000_000))
        (directory / "rds.pem").chmod(0o644)
        try:
            keycloak_secret = aws("ssm", "get-parameter", "--name",
                                  "/huellamap/qa/rds/rehearsal/keycloak/DB_PASSWORD",
                                  "--with-decryption")["Parameter"]["Value"]
            reports_secret = aws("ssm", "get-parameter", "--name",
                                 "/huellamap/qa/rds/rehearsal/reports/DB_PASSWORD",
                                 "--with-decryption")["Parameter"]["Value"]
            dsn = (f"jdbc:postgresql://{host}:5432/{{database}}"
                   "?sslmode=verify-full&sslrootcert=/run/hm36-rds.pem&connectTimeout=5")
            identity = {
                "KC_DB_URL": dsn.format(database=IDENTITY_DB),
                "KC_DB_USERNAME": IDENTITY_DB, "KC_DB_PASSWORD": keycloak_secret,
                "KC_HTTP_HOST": "127.0.0.1", "KC_HTTP_PORT": "28081",
                "KC_HTTP_MANAGEMENT_PORT": "29001", "KC_HTTP_ENABLED": "true",
                "KC_HOSTNAME": "http://127.0.0.1:28081/auth", "KC_HOSTNAME_STRICT": "false",
                "KC_CACHE": "local", "KC_DB_POOL_MAX_SIZE": "10",
            }
            reports = {
                "REPORTS_DB_URL": dsn.format(database=REPORTS_DB)
                + "&options=-c%20default_transaction_read_only%3Don",
                "REPORTS_DB_USER": REPORTS_DB, "REPORTS_DB_PASSWORD": reports_secret,
                "DB_POOL_SIZE": "8", "SERVER_ADDRESS": "127.0.0.1", "PORT": "28082",
                "OIDC_ISSUER_URI": ISSUER,
                "OIDC_JWKS_URI": ISSUER + "/protocol/openid-connect/certs",
                "OIDC_AUDIENCE": "reports-service",
                "GROQ_ENABLED": "false", "N8N_ENABLED": "false", "GEOCODING_ENABLED": "false",
                "HUELLAMAP_EVENTS_ENABLED": "false", "KAFKA_BOOTSTRAP_SERVERS": "127.0.0.1:1",
                "SPRING_FLYWAY_ENABLED": "false", "S3_ENDPOINT": "http://127.0.0.1:1",
                "S3_SIGNING_ENDPOINT": "http://127.0.0.1:1", "AWS_EC2_METADATA_DISABLED": "true",
            }
            launch("hm36-rds-auth-keycloak", image("identity-service"), directory, identity,
                   ("start", "--optimized"))
            created.append("hm36-rds-auth-keycloak")
            launch("hm36-rds-auth-reports", image("reports-service"), directory, reports)
            created.append("hm36-rds-auth-reports")
            wait(ISSUER + "/.well-known/openid-configuration")
            wait("http://127.0.0.1:28082/api/reports?page=0&size=1")

            redirect = urllib.parse.urlsplit(oidc.REDIRECT_URI)
            callback_host = "127.0.0.1" if redirect.hostname == "localhost" else redirect.hostname
            callback = http.server.HTTPServer((callback_host, redirect.port), oidc.CallbackHandler)
            callback_thread = threading.Thread(target=callback.serve_forever, daemon=True)
            callback_thread.start()

            with urllib.request.urlopen(ISSUER + "/.well-known/openid-configuration", timeout=20) as response:
                discovery = json.loads(response.read().decode("utf-8"))
            if discovery.get("issuer") != ISSUER:
                raise SystemExit("The restored realm did not use the loopback issuer.")

            sessions = []
            for username, password in credentials:
                tokens, claims = oidc.submit_authorization("login", discovery, ISSUER, username, password, None)
                sessions.append((tokens, claims))
            if sessions[0][1]["sub"] == sessions[1][1]["sub"]:
                raise SystemExit("The two authorized users resolved to the same subject.")
            print("Identity: authorized users completed Authorization Code + PKCE against restored data.", flush=True)

            token_a, token_b = sessions[0][0]["access_token"], sessions[1][0]["access_token"]
            status, mine_a = get_json("http://127.0.0.1:28082/api/reports/mine", token_a)
            if status != 200 or not isinstance(mine_a, list):
                raise SystemExit("The owner could not read /mine from restored data.")
            status, mine_b = get_json("http://127.0.0.1:28082/api/reports/mine", token_b)
            if status != 200 or not isinstance(mine_b, list):
                raise SystemExit("The non-owner could not read /mine from restored data.")
            ids_a, ids_b = report_ids(mine_a), report_ids(mine_b)
            if ids_a & ids_b:
                raise SystemExit("Restored owner-scoped listings overlap.")
            if ids_a:
                owner_id = sorted(ids_a)[0]
                status, detail = get_json(f"http://127.0.0.1:28082/api/reports/{owner_id}", token_a)
                if status != 200 or detail.get("id") != owner_id:
                    raise SystemExit("The restored owner could not read an owned report.")
                print("Reports: owner read access verified against restored data.", flush=True)
            status, public = get_json("http://127.0.0.1:28082/api/reports?page=0&size=50")
            if status != 200 or not isinstance(public, list):
                raise SystemExit("The public listing failed against restored data.")
            candidates = sorted(report_ids(public) - ids_a)
            if not candidates:
                raise SystemExit("No restored public report is owned by a different user; non-owner access is unevidenced.")
            status, _ = get_json(f"http://127.0.0.1:28082/api/reports/{candidates[0]}",
                                 token_a, method="PATCH", value={"description": "unauthorized"})
            if status != 403:
                raise SystemExit("The non-owner edit was not rejected against restored data.")
            status, _ = get_json("http://127.0.0.1:28082/api/reports/mine")
            if status != 401:
                raise SystemExit("Anonymous restored /mine did not return 401.")
            print("Reports: non-owner edit rejected and anonymous /mine rejected.", flush=True)

            replay_rejections = 0
            logout_revocations = 0
            for tokens, _ in sessions:
                refreshed = oidc.refresh_tokens(discovery, tokens["refresh_token"])
                try:
                    oidc.assert_invalid_refresh(discovery, tokens["refresh_token"])
                except AssertionError as error:
                    if str(error) != "An expired or rotated refresh token was accepted.":
                        raise
                else:
                    replay_rejections += 1
                oidc.logout_and_assert_refresh_revoked(discovery, refreshed["refresh_token"])
                logout_revocations += 1
            print(f"Identity: refresh replay rejected for {replay_rejections}/{len(sessions)} users; "
                  f"logout revoked {logout_revocations}/{len(sessions)} refresh tokens.", flush=True)
            if replay_rejections != len(sessions):
                raise SystemExit("Restored Keycloak accepted reuse of a refresh token.")
        finally:
            if callback is not None:
                callback.shutdown()
                callback.server_close()
            if callback_thread is not None:
                callback_thread.join(timeout=5)
            for name in reversed(created):
                running = docker("ps", "-q", "--filter", f"name=^/{name}$")
                if running:
                    docker("stop", "-t", "10", name)


if __name__ == "__main__":
    main()
