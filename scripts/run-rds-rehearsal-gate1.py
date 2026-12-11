#!/usr/bin/env python3
"""HM-36 Gate 1: authenticated restored-data E2E with disposable users."""

import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import tempfile
import uuid
import urllib.error
import urllib.parse
import urllib.request

RUNTIME = Path(os.environ.get("HM36_GATE1_DIR", "/tmp/hm36-gate1"))
REPO = RUNTIME / "repo"
APP_SECRETS = Path("/run/huellamap-gate1/rehearsal-admin.env")
REGION = "us-east-1"
ACCOUNT = "485209667102"
RDS_INSTANCE = "huellamap-qa-postgres"
REALM = "huellamap"
BASE = "http://127.0.0.1:28081/auth"
KC_NAME = "hm36-g1-keycloak"
CA_URL = "https://truststore.pki.rds.amazonaws.com/us-east-1/us-east-1-bundle.pem"
PSQL_IMAGE = "postgres:16-alpine"
KEYCLOAK_CA_CONTAINER = "/run/hm36-rds.pem"
STATE = RUNTIME / "state.json"
ACCOUNTS = RUNTIME / "accounts.json"
FIXTURE = RUNTIME / "fixture.json"


def private_write(path, text):
    descriptor, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def checkpoint(state):
    private_write(STATE, json.dumps(state, indent=2) + "\n")


def run(args, **kwargs):
    return subprocess.run(args, capture_output=True, text=True, check=False, **kwargs)


def docker(*args, check=True):
    result = run(["docker", *args])
    if check and result.returncode:
        raise SystemExit(f"Docker operation failed: {args[0]}")
    return result


def aws(*args):
    result = run(["aws", "--region", REGION, "--output", "json", *args])
    if result.returncode:
        raise SystemExit(f"AWS operation failed: {args[0]} {args[1]}")
    return json.loads(result.stdout)


def active_image(service):
    image = os.environ.get("HM36_REHEARSAL_" + service.split("-")[0].upper() + "_IMAGE", "")
    import re
    if not re.fullmatch(re.escape(f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/huellamap/{service}@sha256:") + r"[a-f0-9]{64}", image):
        raise SystemExit(f"Unexpected active image for {service}.")
    return image


def app_admin_credentials():
    if APP_SECRETS.is_symlink() or APP_SECRETS.stat().st_uid != 0 or APP_SECRETS.stat().st_mode & 0o077:
        raise SystemExit("Use a root-owned rehearsal credential file with mode 0600.")
    username = password = None
    for line in APP_SECRETS.read_text(encoding="utf-8").splitlines():
        if line.startswith("KC_BOOTSTRAP_ADMIN_USERNAME="):
            username = line.split("=", 1)[1]
        elif line.startswith("KC_BOOTSTRAP_ADMIN_PASSWORD="):
            password = line.split("=", 1)[1]
    if not username or not password:
        raise SystemExit("The application secret bundle lacks Keycloak admin credentials.")
    return username, password


def rds_target():
    info = aws(
        "rds", "describe-db-instances", "--db-instance-identifier", RDS_INSTANCE
    )["DBInstances"][0]
    if info["PubliclyAccessible"] or info["DBInstanceStatus"] != "available" or not info["StorageEncrypted"]:
        raise SystemExit("Unexpected RDS target.")
    return info["Endpoint"]["Address"]


def ssm_secret(name):
    value = aws(
        "ssm", "get-parameter", "--name", name, "--with-decryption"
    )["Parameter"]["Value"]
    if not value:
        raise SystemExit("Empty SecureString.")
    return value


def download_ca():
    destination = RUNTIME / "rds.pem"
    with urllib.request.urlopen(CA_URL, timeout=20) as response:
        payload = response.read(1_000_000)
    if b"-----BEGIN CERTIFICATE-----" not in payload:
        raise SystemExit("The AWS RDS trust bundle is malformed.")
    destination.write_bytes(payload)
    destination.chmod(0o644)


def start_keycloak(host, keycloak_password, image):
    env_file = RUNTIME / "keycloak.env"
    private_write(
        env_file,
        "\n".join([
            f"KC_DB_URL=jdbc:postgresql://{host}:5432/keycloak_rehearsal"
            f"?sslmode=verify-full&sslrootcert={KEYCLOAK_CA_CONTAINER}&connectTimeout=5",
            "KC_DB_USERNAME=keycloak_rehearsal",
            f"KC_DB_PASSWORD={keycloak_password}",
        ]) + "\n",
    )
    docker("rm", "-f", KC_NAME, check=False)
    result = docker(
        "run", "-d", "--rm", "--name", KC_NAME, "--network", "host",
        "--label", "huellamap.purpose=hm36-gate1",
        "--mount", f"type=bind,src={RUNTIME / 'rds.pem'},dst={KEYCLOAK_CA_CONTAINER},readonly",
        "--env-file", str(env_file),
        "--env", "KC_HTTP_HOST=127.0.0.1",
        "--env", "KC_HTTP_PORT=28081",
        "--env", "KC_HTTP_MANAGEMENT_PORT=29001",
        "--env", "KC_HTTP_ENABLED=true",
        "--env", f"KC_HOSTNAME={BASE}",
        "--env", "KC_HOSTNAME_STRICT=false",
        "--env", "KC_CACHE=local",
        "--env", "KC_DB_POOL_MAX_SIZE=10",
        image, "start", "--optimized",
    )
    env_file.unlink(missing_ok=True)
    container = result.stdout.strip()
    if not container:
        raise SystemExit("Keycloak did not start.")
    for attempt in range(150):
        status, _, _ = http("GET", f"{BASE}/realms/{REALM}/.well-known/openid-configuration")
        if status == 200:
            return container
        if attempt % 5 == 0:
            probe = docker("inspect", "--format", "{{.State.Running}}", KC_NAME, check=False)
            if probe.returncode != 0 or probe.stdout.strip() != "true":
                docker("logs", "--tail", "80", KC_NAME, check=False)
                docker("rm", "-f", KC_NAME, check=False)
                raise SystemExit("Restored Keycloak container exited before becoming ready.")
        time.sleep(2)
    docker("logs", "--tail", "30", KC_NAME, check=False)
    docker("rm", "-f", KC_NAME, check=False)
    raise SystemExit("Restored Keycloak did not become ready.")


def stop_keycloak():
    docker("rm", "-f", KC_NAME, check=False)


def http(method, url, token=None, form=None, value=None):
    headers = {}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if form is not None:
        data = urllib.parse.urlencode(form).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif value is not None:
        data = json.dumps(value).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read(), response.headers
    except urllib.error.HTTPError as error:
        return error.code, error.read(), error.headers
    except (urllib.error.URLError, ConnectionError, TimeoutError):
        return 0, b"", {}


def admin_token(username, password):
    status, body, _ = http(
        "POST", f"{BASE}/realms/master/protocol/openid-connect/token",
        form={
            "grant_type": "password",
            "client_id": "admin-cli",
            "username": username,
            "password": password,
        },
    )
    if status != 200:
        raise SystemExit("Keycloak administrator authentication failed.")
    token = json.loads(body).get("access_token")
    if not token:
        raise SystemExit("Keycloak did not return an administrator token.")
    return token


def create_user(token, username, password):
    status, body, headers = http(
        "POST", f"{BASE}/admin/realms/{REALM}/users", token=token,
        value={
            "username": username,
            "email": f"{username}@example.invalid",
            "firstName": "HM36",
            "lastName": "Gate1",
            "enabled": True,
            "emailVerified": True,
            "requiredActions": [],
        },
    )
    if status != 201:
        raise SystemExit(f"Could not create a disposable user (HTTP {status}).")
    location = headers.get("Location", "")
    subject = location.rstrip("/").rsplit("/", 1)[-1]
    if not subject:
        raise SystemExit("Keycloak did not return the disposable user identifier.")
    status, _, _ = http(
        "PUT", f"{BASE}/admin/realms/{REALM}/users/{subject}/reset-password",
        token=token,
        value={"type": "password", "value": password, "temporary": False},
    )
    if status not in (204, 200):
        raise SystemExit("Could not set the disposable user password.")
    status, body, _ = http("GET", f"{BASE}/admin/realms/{REALM}/roles/USER", token=token)
    if status == 200:
        role = json.loads(body)
        http(
            "POST", f"{BASE}/admin/realms/{REALM}/users/{subject}/role-mappings/realm",
            token=token, value=[role],
        )
    return subject


def delete_user(token, user):
    subject = user.get("subject")
    if not subject:
        query = urllib.parse.urlencode({"username": user["username"], "exact": "true"})
        status, body, _ = http("GET", f"{BASE}/admin/realms/{REALM}/users?{query}", token=token)
        if status != 200:
            raise SystemExit("Disposable user search failed.")
        matches = [row for row in json.loads(body) if row.get("username") == user["username"]]
        if not matches:
            return
        if len(matches) != 1:
            raise SystemExit("Disposable username was not unique.")
        subject = matches[0]["id"]
    status, _, _ = http("DELETE", f"{BASE}/admin/realms/{REALM}/users/{uuid.UUID(subject)}", token=token)
    if status not in (204, 404):
        raise SystemExit("Disposable user deletion failed.")



def psql(host, password, statement):
    env_file = RUNTIME / "reports.env"
    private_write(env_file, f"PGPASSWORD={password}\n")
    try:
        result = run(
            [
                "docker", "run", "--rm", "-i", "--network", "host",
                "--env-file", str(env_file),
                "--env", f"PGHOST={host}",
                "--env", "PGUSER=reports_rehearsal",
                "--env", "PGDATABASE=reports_rehearsal",
                "--env", "PGSSLMODE=verify-full",
                "--env", f"PGSSLROOTCERT={KEYCLOAK_CA_CONTAINER}",
                "--mount",
                f"type=bind,src={RUNTIME / 'rds.pem'},dst={KEYCLOAK_CA_CONTAINER},readonly",
                PSQL_IMAGE,
                "psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-At",
            ],
            input=statement,
            timeout=120,
        )
    finally:
        env_file.unlink(missing_ok=True)
    if result.returncode:
        raise SystemExit("Restored Reports SQL operation failed.")
    return result.stdout.strip()


def inventory(host, password):
    output = psql(host, password, """
SELECT 'reports_total=' || count(*) FROM reports;
SELECT 'reports_public=' || count(*) FROM reports WHERE status = 'PUBLISHED' AND valid_until > now();
SELECT 'publishers=' || count(DISTINCT publisher_id) FROM reports;
SELECT 'outbox_pending=' || count(*) FROM outbox_event WHERE published_at IS NULL;
SELECT 'flyway_success=' || count(*) FROM flyway_schema_history WHERE success;
""")
    return dict(line.split("=", 1) for line in output.splitlines() if "=" in line)


def set_fixture(host, password, subject, state):
    output = psql(host, password, """
SELECT id || '|' || publisher_id FROM reports
WHERE status = 'PUBLISHED' AND valid_until > now() ORDER BY created_at DESC LIMIT 1;
""")
    if "|" not in output:
        raise SystemExit("No public rehearsal report is available.")
    report_id, original = (str(uuid.UUID(value)) for value in output.split("|"))
    fixture = {"report_id": report_id, "original_publisher": original, "test_publisher": str(uuid.UUID(subject))}
    state["fixture"] = fixture
    checkpoint(state)
    result = psql(host, password, f"""
UPDATE reports SET publisher_id = '{fixture['test_publisher']}'::uuid
WHERE id = '{report_id}'::uuid AND publisher_id = '{original}'::uuid
RETURNING id;
""")
    if result != report_id:
        raise SystemExit("Ownership fixture was not assigned.")
    return fixture


def restore_fixture(host, password, fixture):
    if not fixture:
        return
    report_id = str(uuid.UUID(fixture["report_id"]))
    original = str(uuid.UUID(fixture["original_publisher"]))
    test_publisher = str(uuid.UUID(fixture["test_publisher"]))
    result = psql(host, password, f"""
UPDATE reports SET publisher_id = '{original}'::uuid
WHERE id = '{report_id}'::uuid AND publisher_id IN ('{original}'::uuid, '{test_publisher}'::uuid)
RETURNING id;
""")
    if result != report_id:
        raise SystemExit("Cannot verify restoration of the ownership fixture.")


def cleanup(host, keycloak_password, reports_password, admin_user, admin_password, image, state):
    errors = []

    def attempt(label, operation):
        try:
            return operation()
        except (Exception, SystemExit):
            errors.append(label)
            return None

    def remove(name):
        result = docker("rm", "-f", name, check=False)
        if result.returncode and "No such container" not in result.stderr:
            raise SystemExit("Container removal failed.")

    for name in ("hm36-rds-auth-keycloak", "hm36-rds-auth-reports", KC_NAME):
        attempt("remove " + name, lambda name=name: remove(name))
    if state.get("users"):
        def authenticate():
            start_keycloak(host, keycloak_password, image)
            return admin_token(admin_user, admin_password)
        token = attempt("authenticate for disposable user cleanup", authenticate)
        if token:
            for label, user in state["users"].items():
                attempt("delete disposable user " + label, lambda user=user: delete_user(token, user))
        attempt("stop cleanup Keycloak", lambda: remove(KC_NAME))
    def restore_journaled_fixture():
        fixture = state.get("fixture")
        if not fixture and FIXTURE.exists():
            fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        if fixture and "test_publisher" not in fixture:
            fixture = dict(fixture, test_publisher=state["users"]["a"]["subject"])
        restore_fixture(host, reports_password, fixture)
    attempt("restore original owner", restore_journaled_fixture)
    after = attempt("verify Reports inventory", lambda: inventory(host, reports_password))
    if after != state.get("before"):
        errors.append("Reports inventory differs")
    for path in (ACCOUNTS, RUNTIME / "keycloak.env", RUNTIME / "reports.env"):
        attempt("remove " + path.name, lambda path=path: path.unlink(missing_ok=True))
    if not errors:
        for path in (FIXTURE, RUNTIME / "rds.pem"):
            attempt("remove " + path.name, lambda path=path: path.unlink(missing_ok=True))
    if errors:
        raise SystemExit("Gate 1 cleanup incomplete; state retained: " + "; ".join(errors))
    STATE.unlink(missing_ok=True)
    print("CLEANUP_OK: disposable users deleted, fixture restored, inventory unchanged.", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cleanup-only", action="store_true")
    args = parser.parse_args()
    RUNTIME.mkdir(mode=0o700, parents=True, exist_ok=True)
    RUNTIME.chmod(0o700)
    import fcntl

    with (RUNTIME / ".gate1.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Another Gate 1 operation owns the recovery journal.") from None
        run_locked(args)


def run_locked(args):
    if not REPO.is_dir():
        raise SystemExit("The staged repository is missing.")
    if aws("sts", "get-caller-identity")["Account"] != ACCOUNT:
        raise SystemExit("Unexpected AWS account.")
    if docker("ps", "-q", "--filter", "label=com.docker.compose.project=huellamap-qa-app").stdout.strip():
        raise SystemExit("Gate 1 must not run alongside live QA services.")
    host = rds_target()
    admin_user, admin_password = app_admin_credentials()
    keycloak_password = ssm_secret("/huellamap/qa/rds/rehearsal/keycloak/DB_PASSWORD")
    reports_password = ssm_secret("/huellamap/qa/rds/rehearsal/reports/DB_PASSWORD")
    image = active_image("identity-service")

    if STATE.exists() and not args.cleanup_only:
        raise SystemExit("Existing journal; run --cleanup-only before another test.")
    download_ca()
    if args.cleanup_only:
        if not STATE.exists():
            raise SystemExit("No Gate 1 state file is present.")
        cleanup(host, keycloak_password, reports_password, admin_user, admin_password, image,
                json.loads(STATE.read_text(encoding="utf-8")))
        return

    before = inventory(host, reports_password)
    if int(before.get("reports_public", "0")) < 2:
        raise SystemExit("At least two public restored reports are required for the ownership checks.")
    state = {"before": before, "users": {}, "fixture": None}
    checkpoint(state)
    passwords = {}
    try:
        start_keycloak(host, keycloak_password, image)
        token = admin_token(admin_user, admin_password)
        suffix = secrets.token_hex(4)
        for label in ("a", "b"):
            username = f"hm36-gate1-{suffix}-{label}"
            password = secrets.token_hex(24)
            state["users"][label] = {"username": username}
            checkpoint(state)
            state["users"][label]["subject"] = create_user(token, username, password)
            passwords[label] = password
            checkpoint(state)
        fixture = set_fixture(host, reports_password, state["users"]["a"]["subject"], state)
        stop_keycloak()
        print(
            f"PROVISION_OK users=2 distinct_subjects="
            f"{state['users']['a']['subject'] != state['users']['b']['subject']} "
            f"before={before}",
            flush=True,
        )

        env = os.environ.copy()
        env.update({
            "QA_E2E_USER_A_USERNAME": state["users"]["a"]["username"],
            "QA_E2E_USER_A_PASSWORD": passwords["a"],
            "QA_E2E_USER_B_USERNAME": state["users"]["b"]["username"],
            "QA_E2E_USER_B_PASSWORD": passwords["b"],
        })
        result = run(
            [sys.executable, str(REPO / "scripts" / "e2e-rds-authenticated.py")],
            cwd=str(REPO), env=env, timeout=900,
        )
        for line in result.stdout.splitlines():
            if line.startswith(("PASS:", "Identity:", "Reports:")):
                print(line, flush=True)
        if result.returncode:
            raise SystemExit("Authenticated restored-data E2E failed.")
    finally:
        cleanup(host, keycloak_password, reports_password, admin_user, admin_password, image, state)


if __name__ == "__main__":
    main()
