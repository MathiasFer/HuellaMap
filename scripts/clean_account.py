#!/usr/bin/env python3
"""Build QA or PROD in an AWS account, and rebuild it in another one.

  release  --output DIR                     build the images and the web from this commit (or use a CI candidate)
  up       --environment qa --account ID --host NAME --release DIR --academy-lab-role [--restore DIR]
  status   --environment qa --account ID
  events   --environment qa --account ID --set outbox=on
  backup   --environment qa --account ID --output DIR [--start-database]
  verify   --input DIR [--rehearse]         check a backup without AWS, and restore it in a local container

Only for QA, which is destroyed between the sessions of AWS Academy (docs/ephemeral-qa.md):
  split    --environment qa --account ID [--apply]   move the persistent resources to their own Terraform state
  down     --environment qa --account ID --output DIR   verified backup and destruction; "up" rebuilds everything
  ready    --environment qa --account ID             fails if QA is not running, for the workflows
  inputs   --environment qa --account ID             Terraform input for the workflows, without images or secrets
  unlock   --environment qa --account ID             remove the lock of a computer that stopped
  session  --environment qa --account ID [--remaining HH:MM] [--watch]   record the end of the lab session, or show the time left
  contain  --environment qa --account ID [--delete-load-balancers]   stop what costs money when a teardown cannot finish

"up" can be repeated at any time. It continues where it stopped, and with a new --release it updates the services.
Everything that depends on the account is calculated from --account or read from AWS; nothing is written in Git.
The progress is stored in the state bucket of the account, so another computer can continue.

Expired credentials and a replaced account are different situations:
  same account   refresh the AWS credentials and repeat the same command.
  new account    use its credentials and its number in --account, with --restore to bring the data.
The command stops if the credentials belong to another account.

Exit code 3 means that it waits for a manual step, which it prints. See docs/account-replacement.md.
"""
import argparse
import base64
import collections
import concurrent.futures
import contextlib
import datetime
import getpass
import hashlib
import hmac
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
STACK = ROOT / "infrastructure/terraform/stacks/clean-platform"
SETTINGS = ROOT / "infrastructure/terraform/environments/clean.json"
PERSISTENT_STACK = ROOT / "infrastructure/terraform/stacks/clean-persistent"
STAGES = ("foundation", "data", "identity", "services", "running")
# Search and Analytics are projections: a new account rebuilds them from Reports. Their dumps are a safety copy.
DATABASES = ("keycloak", "reports", "n8n")
PROJECTIONS = ("search", "analytics")
SERVICES = ("identity-service", "reports-service", "search-service", "analytics-service")
EVENTS = ("search_consumer", "analytics_consumer", "outbox", "backfill", "n8n",
          "map_consumer", "external_reports", "organization_batches")
# Services of HM-68, all off by default: {service: its database in the existing RDS}. Deduplication uses Supabase, which is outside
# AWS, and Enrichment uses MongoDB, in the data volume.
INTEGRATION = {"map": "map", "organization": "organizations", "scraper": "scraper", "enrichment": None, "deduplication": None}
# Secrets that nobody can generate. Without the ones of a service, "up" stops before anything is billed.
INTEGRATION_SECRETS = {"scraper": ("scraper/session", "scraper/sources"), "deduplication": (
    "deduplication/url", "deduplication/migration-url", "deduplication/database-ca-pem")}
ENRICHMENT_KEY = "enrichment/groq-api-key"
# Not in the photo backup: uploads that still have their metadata, kept for one day, and files that Terraform writes.
NOT_PHOTOS = ("incoming/", "platform/")
# Losing one of these means losing data, the public address or the approved images.
PROTECTED = {"aws_db_instance", "aws_ebs_volume", "aws_lb", "aws_vpc", "aws_acm_certificate", "aws_ecr_repository",
             "aws_apigatewayv2_api"}
DATA_PARAMETERS = ("kafka/ca-pem", "search/elasticsearch-ca-pem", "automation/N8N_WEBHOOK_CA_PEM", *(
    f"kafka/{name}/{part}-pem" for name in ("reports", "search", "analytics") for part in ("certificate", "key")))
BROKER_PARAMETERS = tuple(
    f"reports-service/ecs/BROKER_{name}" for name in ("CLIENT_P12", "STORE_PASSWORD", "SERVER_CA", "RENEWAL_CA"))
N8N_KEY = "automation/N8N_ENCRYPTION_KEY"
GROQ_KEY = "reports-service/ecs/GROQ_API_KEY"
DNS_TOKEN = "dns/DYNV6_TOKEN"


def enabled(state):
    return [name for name in INTEGRATION if state.get("integration", {}).get(name)]


def integration_databases(state):
    """Also the ones of a service that was turned off: its data stays in RDS, and in the backups."""
    return tuple(database for name, database in INTEGRATION.items() if database and name in state.get("integration", {}))


def integration_parameters(state):
    """What the data host publishes for the enabled services."""
    names, found = enabled(state), []
    if names:
        found += [f"kafka/{name}/{part}-pem" for name in names for part in ("certificate", "key")]
        found += [f"rabbitmq/{name}/url" for name in (*names, "reports") if name != "map"]
        found += ["mongodb/enrichment/url"] if "enrichment" in names else []
        found += ["mqtt/scraper/url"] if "scraper" in names else []
    return tuple(found)


HOSTS = ("data", "storage-broker-primary", "storage-broker-secondary")
HOST_READY = "data/host-ready"
# The data host waits for it before n8n starts.
DATABASE_HOST = "data/database-host"
# Every request starts the AWS CLI again, about 2 seconds. This is how many of the backup run at the same time.
REQUESTS = 6
RELEASES = "app/releases"
DATABASE_ADDRESS = "module.postgres_rds[0].aws_db_instance.this"
JOBS = ROOT / "infrastructure/database-bootstrap"
# What stays in the state path that QA used before its separation. The workflows of a branch without the separation still use that
# path and know no lock. Terraform refuses this format in every command that reads a state, so they fail before planning anything.
SEPARATED = "separated_environment"
FENCE = {"version": 99, "terraform_version": "99.0.0", "huellamap_fence":
         "QA was separated into clean-persistent and clean-disposable. This code is older than that. Promote dev to qa first."}
AMI = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"


class Waiting(Exception):
    """A manual step outside AWS is pending."""


def script(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def now():
    return datetime.datetime.now(datetime.timezone.utc)


def moment(value):
    """AWS CLI timestamps: text by default, or a number if its configuration says so."""
    return datetime.datetime.fromtimestamp(value, datetime.timezone.utc) if isinstance(value, (int, float)) \
        else datetime.datetime.fromisoformat(value)


def failure(command, result):
    lines = (result.stderr or b"").decode(errors="replace").strip().splitlines()
    return SystemExit(f"{' '.join(command[:3])} failed" + (f": {lines[-1][:300]}" if lines else ""))


def execute(command, data=None, show=False, env=None, check=True):
    """Run a program. Its output is captured unless show is set, and errors never repeat the arguments."""
    program = shutil.which(command[0])
    if not program:
        raise SystemExit(f"{command[0]} is not installed")
    pipe = None if show else subprocess.PIPE
    result = subprocess.run([program, *command[1:]], input=data, stdout=pipe, stderr=pipe,
                            env={**os.environ, **(env or {})}, check=False)
    if check and result.returncode:
        raise failure(command, result)
    return result


def each(work, items, limit=REQUESTS):
    """work(item) of every item, in order, with at most limit at the same time. The first failure is raised as it is: nothing else
    starts, and the requests that already started finish first. Only for reads: an interruption can leave some of them done."""
    pool, pending = concurrent.futures.ThreadPoolExecutor(limit), collections.deque()
    try:
        for item in items:
            if len(pending) == limit:
                yield pending.popleft().result()
            pending.append(pool.submit(work, item))
        while pending:
            yield pending.popleft().result()
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def private_file(path, data):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as stream:
        stream.write(data)


def outside_repository(folder):
    folder = Path(folder).resolve()
    if folder.is_relative_to(ROOT) or (folder.exists() and any(folder.iterdir())):
        raise SystemExit("Use an empty folder outside the repository")
    return folder


def variables(settings, environment, account, state, stage):
    """Terraform input of one stage. Every stage contains the previous ones."""
    project, region, network, host = settings["project"], settings["region"], settings[environment], state["host"]
    reached = STAGES.index(stage)
    role = f"arn:aws:iam::{account}:role/LabRole"
    ssm = f"arn:aws:ssm:{region}:{account}:parameter/{project}/{environment}"
    registry = f"{account}.dkr.ecr.{region}.amazonaws.com/{project}"
    ca, images = settings["rds_ca_sha256"], state.get("images", {})
    issuer = f"https://{host}/auth/realms/huellamap"
    persistent, database = state.get("persistent"), dict(settings["postgres"])
    if persistent:
        database["disposable"] = True
        if state.get("recovery") and state.get("source") != "dumps":
            database["snapshot_identifier"] = state["recovery"]["database"]
    values = {
        "project_name": project, "environment": environment, "aws_region": region, "expected_account_id": account,
        "vpc_cidr": network["vpc_cidr"], "public_subnet_cidrs": network["public_subnet_cidrs"],
        "private_subnet_cidrs": network["private_subnet_cidrs"],
        "academy_lab_role": state["academy_lab_role"],
        "persistent": persistent, "certificate_domains": [] if persistent else [host],
        "photo_bucket_name": f"{project}-photos-{environment}-{account}",
        "postgres_rds": database,
        "database_bootstrap": {"execution_role_arn": role, "rds_ca_sha256": ca},
        # The script protects the temporary bucket itself, so a backup never applies Terraform.
        "database_restore_storage": False,
    }
    services, databases = enabled(state), integration_databases(state)
    if databases:
        values["database_bootstrap"]["extra_databases"] = sorted(databases)
    if environment == "qa" and network.get("database_bastion_instance_profile"):
        values["database_bastion"] = {
            "ami_id": state["ami_id"], "instance_profile_name": network["database_bastion_instance_profile"],
        }
    # In QA the data host starts together with RDS and waits for the verified databases.
    if reached >= STAGES.index("data") or persistent:
        values["data_host"] = {"private_ip": network["data_host_ip"], "ami_id": state["ami_id"],
                               "instance_profile_name": "LabInstanceProfile", "rds_ca_sha256": ca}
        if services:
            values["data_host"]["messaging_role_arn"] = role
        if environment == "qa" and network.get("observability") is True:
            values["observability"] = True
    if reached >= STAGES.index("identity"):
        values |= {
            "lb_https_enabled": True, "lb_certificate_arn": state["certificate_arn"],
            "identity_ecs": {"rds_ca_sha256": ca, "desired_count": 1, "forward_auth": True, "hostname": host,
                             "execution_role_arn": role, "database_password_arn": f"{ssm}/identity-service/DB_PASSWORD"},
            "release_images": {"identity-service": images["identity-service"]},
        }
    if reached >= STAGES.index("services"):
        running = stage == "running"
        data_host = network["data_host_ip"]

        def projection(name, **extra):
            return {"execution_role_arn": role, "database_user": name, "database_secret_arn": f"{ssm}/{name}/db-password",
                    "kafka_bootstrap": f"{data_host}:9094", "cors_origins": [f"https://{host}"], "expose": True,
                    "kafka_tls": {"ca_arn": f"{ssm}/kafka/ca-pem", "certificate_arn": f"{ssm}/kafka/{name}/certificate-pem",
                                  "key_arn": f"{ssm}/kafka/{name}/key-pem"}, **extra}

        secrets = {"REPORTS_DB_PASSWORD": f"{ssm}/reports-service/ecs/REPORTS_DB_PASSWORD"}
        if state.get("groq"):
            secrets["GROQ_API_KEY"] = f"{ssm}/{GROQ_KEY}"
        values |= {
            "reports_http_api": {"issuer": issuer, "origin_server_name": host},
            "storage_broker": {"ami_id": state["ami_id"], "renewer_image": f"{registry}/storage-renewer@{images['storage-renewer']}",
                               "instance_profile_name": "LabInstanceProfile", "role_name": "LabRole"},
            "reports_ecs_intermediary": {
                "mode": "intermediary", "execution_role_arn": role, "desired_count": int(running), "forward_reports": running,
                "intermediary": {"rds_ca_sha256": ca}, "secrets": secrets,
                "environment": {"REPORTS_DB_USER": "reports", "KAFKA_BOOTSTRAP_SERVERS": "127.0.0.1:1", "N8N_ENABLED": "false",
                                "OIDC_AUDIENCE": "reports-service", "OIDC_ISSUER_URI": issuer,
                                "OIDC_JWKS_URI": f"{issuer}/protocol/openid-connect/certs",
                                "GROQ_ENABLED": str(bool(state.get("groq"))).lower()}},
            "projection_ecs": {
                "search": projection("search", elasticsearch_url=f"https://{data_host}:9200",
                                     elasticsearch_user="huellamap_search",
                                     elasticsearch_secret=f"{ssm}/search/elasticsearch-password",
                                     elasticsearch_ca_arn=f"{ssm}/search/elasticsearch-ca-pem"),
                "analytics": projection("analytics")},
            "web_ecs": {"execution_role_arn": role},
            "release_images": {name: images[name] for name in (*SERVICES, "web")},
        }
        if "map" in services:
            values["projection_ecs"]["map"] = projection("map")
        if others := [name for name in services if name != "map"]:
            values["integration_ecs"] = {name: {"execution_role_arn": role, "desired_count": int(running)} for name in others}
        if "scraper" in others and state.get("scraper_overlap") is not None:
            values["scraper_overlap_minutes"] = state["scraper_overlap"]
        if "enrichment" in others and state.get("enrichment_groq"):
            values["enrichment_provider"] = "groq"
        values["release_images"] |= {f"{name}-service": images[f"{name}-service"] for name in services}
        if running:
            values["events"] = {name: bool(state.get("events", {}).get(name)) for name in EVENTS}
    return values


def workflow_inputs(values):
    """QA_CLEAN_TFVARS_JSON. The images come from the release manifest, and Terraform ignores the snapshot of an existing RDS."""
    database = {name: value for name, value in values["postgres_rds"].items() if name != "snapshot_identifier"}
    return {**{name: value for name, value in values.items() if name != "release_images"}, "postgres_rds": database}


def persistent_variables(settings, environment, account, state):
    """Terraform input of the resources that survive a teardown."""
    network = settings[environment]
    repositories = sorted(f"{name}-service" for name in state.get("integration", {}))
    return {
        **({"integration_repositories": repositories} if repositories else {}),
        "project_name": settings["project"], "environment": environment, "aws_region": settings["region"],
        "expected_account_id": account, "certificate_domains": [state["host"]],
        **{name: network[name] for name in ("vpc_cidr", "public_subnet_cidrs", "private_subnet_cidrs")},
        "photo_bucket_name": f"{settings['project']}-photos-{environment}-{account}",
        # Terraform ignores it while the volume exists.
        "data_volume": {"snapshot_id": (state.get("recovery") or {}).get("volume")},
    }


def presign(region, bucket, key, credentials, method="PUT", moment=None, expires=900):
    """Temporary upload address. The AWS CLI can only sign downloads."""
    moment = moment or datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    scope = f"{moment[:8]}/{region}/s3/aws4_request"
    host = f"{bucket}.s3.{region}.amazonaws.com"
    query = {"X-Amz-Algorithm": "AWS4-HMAC-SHA256", "X-Amz-Credential": f"{credentials['AccessKeyId']}/{scope}",
             "X-Amz-Date": moment, "X-Amz-Expires": str(expires), "X-Amz-SignedHeaders": "host"}
    if credentials.get("SessionToken"):
        query["X-Amz-Security-Token"] = credentials["SessionToken"]
    encoded = "&".join(f"{name}={urllib.parse.quote(query[name], safe='')}" for name in sorted(query))
    path = "/" + urllib.parse.quote(key)
    request = "\n".join((method, path, encoded, f"host:{host}", "", "host", "UNSIGNED-PAYLOAD"))
    text = "\n".join(("AWS4-HMAC-SHA256", moment, scope, hashlib.sha256(request.encode()).hexdigest()))
    signature = ("AWS4" + credentials["SecretAccessKey"]).encode()
    for part in (moment[:8], region, "s3", "aws4_request", text):
        signature = hmac.new(signature, part.encode(), hashlib.sha256).digest()
    return f"https://{host}{path}?{encoded}&X-Amz-Signature={signature.hex()}"


class Vault:
    """Encrypted files outside AWS, in the format of the first QA backup: gpg, AES-256 and one passphrase."""

    typed = None

    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        self.passphrase = os.environ.get("HUELLAMAP_BACKUP_PASSPHRASE") or Vault.typed or getpass.getpass("Backup passphrase: ")
        Vault.typed = self.passphrase
        if len(self.passphrase) < 20 or "\n" in self.passphrase:
            raise SystemExit("The backup passphrase must have at least 20 characters")

    def gpg(self, data, *options):
        # The passphrase is the first line of the input, so it never appears in the process list.
        return execute(["gpg", "--batch", "--quiet", "--pinentry-mode", "loopback", "--passphrase-fd", "0", *options],
                       data=self.passphrase.encode() + b"\n" + data).stdout

    def write(self, name, data):
        path = self.folder / f"{name}.gpg"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.gpg(data, "--symmetric", "--cipher-algo", "AES256"))
        if self.read(name) != data:
            raise SystemExit(f"{name}: the encrypted copy could not be verified")

    def read(self, name):
        return self.gpg((self.folder / f"{name}.gpg").read_bytes(), "--decrypt")

    def names(self, folder):
        return sorted(path.relative_to(self.folder).as_posix()[:-4] for path in (self.folder / folder).glob("*.gpg"))

    def parameter(self, name):
        """Value of a parameter of the original account, or None."""
        for file in ("ssm/parameters.json", "ssm/active-parameters.json"):
            if file in self.names("ssm"):
                return next((row["Value"] for row in json.loads(self.read(file)) if row["Name"].endswith("/" + name)), None)
        return None

    def inventory(self):
        """Rows and content hash of every table, or None in a backup made before they were recorded."""
        return json.loads(self.read("inventory.json")) if (self.folder / "inventory.json.gpg").is_file() else None

    def release(self):
        """Manifest of the sealed release that was active, or None."""
        active = self.parameter(f"{RELEASES}/active")
        return json.loads(self.parameter(f"{RELEASES}/{active}")) if active else None

    def verify(self):
        """Decrypt everything and compare the dumps with the inventory. Needs no AWS access."""
        self.check()
        if not (self.folder / "backup.json").is_file():
            raise SystemExit("The backup has no backup.json, so it was not completed")
        recorded = {path.relative_to(self.folder).as_posix() for path in self.folder.rglob("*.gpg")}
        files = json.loads((self.folder / "backup.json").read_text(encoding="utf-8"))["files"]
        if recorded != set(files):
            raise SystemExit("The backup has files that its manifest does not list")
        for name in files:
            data = self.read(name.removesuffix(".gpg"))
            if name.startswith("db/") and name.endswith(".dump.gpg") and not data.startswith(b"PGDMP"):
                raise SystemExit(f"{name} is not a database dump")
        return len(files)

    def n8n_key(self):
        if "ssm/n8n-encryption-key" in self.names("ssm"):
            return self.read("ssm/n8n-encryption-key").decode()
        return self.parameter(N8N_KEY)

    def seal(self, details, manifest="backup.json"):
        files = {path.relative_to(self.folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                 for path in sorted(self.folder.rglob("*.gpg"))}
        (self.folder / manifest).write_text(json.dumps({**details, "files": files}, indent=2) + "\n", encoding="utf-8")

    def check(self):
        for name in DATABASES:
            if not (self.folder / f"db/{name}.dump.gpg").is_file():
                raise SystemExit(f"The backup has no db/{name}.dump.gpg")
        manifest = self.folder / "backup.json"
        if manifest.is_file():
            for name, digest in json.loads(manifest.read_text(encoding="utf-8"))["files"].items():
                path = self.folder / name
                if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                    raise SystemExit(f"The backup file {name} is missing or damaged")


def differences(expected, found):
    """Tables of the backup that are missing or different. The bootstrap can add tables, never change them."""
    return [f"{database}: {table}" for database, tables in expected.items() for table, content in tables.items()
            if found.get(database, {}).get(table) != content]


def unpack(archive):
    """Files of the backup task, checked with the hashes that it calculated."""
    try:
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            files = {item.name: tar.extractfile(item).read() for item in tar.getmembers() if item.isfile()}
        sums = dict(reversed(line.split(maxsplit=1)) for line in files.pop("SHA256SUMS").decode().splitlines())
    except (tarfile.TarError, KeyError, EOFError):
        raise SystemExit("The backup archive is not complete") from None
    if set(sums) != set(files) or any(hashlib.sha256(files[name]).hexdigest() != digest for name, digest in sums.items()):
        raise SystemExit("The backup archive does not match its hashes")
    inventory = {name.removesuffix(".tsv"): {
        table: [int(rows), digest] for table, rows, digest in (line.split("\t") for line in data.decode().splitlines())}
        for name, data in files.items() if name.endswith(".tsv")}
    return {name.removesuffix(".dump"): data for name, data in files.items() if name.endswith(".dump")}, inventory


def platform_key(environment, separated):
    """State of the clean-platform stack. A separated environment never uses the old path again."""
    return f"clean-{'disposable' if separated else 'platform'}/{environment}.tfstate"


def wrapped_inputs(values):
    """The workflows without the separation look for the account at the first level, so they refuse this value before sealing or
    activating a release. Deploy QA runs no Terraform, so the closed state path alone would not stop it."""
    return {SEPARATED: workflow_inputs(values)}


def complete_release(names, *others):
    """The four services, and optionally the ones of HM-68, each one once."""
    required = {*SERVICES, *others}
    return len(set(names)) == len(names) and required <= set(names) <= required | {f"{name}-service" for name in INTEGRATION}


def same_release(candidate, manifest):
    """The candidate must hold the content of the sealed release, not of an older or newer one."""
    sealed = {row["name"]: row["image_config_digest"] for row in manifest["services"] + manifest["projections"]}
    if {name: entry["image_id"] for name, entry in candidate["images"].items()} != sealed or \
            (candidate["frontend"] or {}).get("sha256") != manifest["web"]["bundle_sha256"]:
        origin = manifest.get("quality_gates", {}).get("candidate", {})
        raise SystemExit(f"--release does not contain the sealed release {manifest['release_id']}, so it was not used. Its candidate is "
                         f"the artifact qa-candidate-{origin.get('attempt', '?')} of the workflow run {origin.get('run_id', '?')}")


class Account:
    def __init__(self, environment, account, yes=False):
        self.settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
        self.environment, self.account, self.yes = environment, account, yes
        self.project, self.region = self.settings["project"], self.settings["region"]
        self.prefix = f"/{self.project}/{environment}/"
        self.state_bucket = f"{self.project}-tfstate-{account}-{self.region}"
        self.photos = f"{self.project}-photos-{environment}-{account}"
        self.transfer = f"{self.project}-restore-{environment}-{account}"
        self.backups = f"{self.project}-backups-{environment}-{account}"
        self.database = f"{self.project}-{environment}-postgres"
        self.unconfirmed_tasks, self.stopped_tasks = {}, set()
        self.state, self.steps, self.began = {}, {}, time.monotonic()
        # PROD is permanent: it keeps one state and has no teardown.
        self.disposable = environment == "qa"
        self.names = f"{self.project}-{environment}"
        self.building = self.locked = self.splitting = False
        # One folder per account, so Terraform never mixes the settings of two accounts.
        self.work = ROOT / ".bootstrap" / f"{environment}-{account}"

    # --- AWS ---------------------------------------------------------------------------------------------------------
    def aws(self, *args, data=None, raw=False, check=True):
        command = ["aws", "--region", self.region, "--output", "json", *args]
        result = execute(command, data=data, check=False)
        if result.returncode:
            # Never confuse a missing resource with credentials that stopped working.
            self.explain((result.stderr or b"").decode(errors="replace"))
            if check:
                raise failure(command, result)
            return None
        return result.stdout if raw else json.loads(result.stdout or b"{}")

    # --- Academy session ---------------------------------------------------------------------------------------------
    @property
    def rules(self):
        return script("academy_session")

    def explain(self, error):
        """Stop with the real cause if the error comes from the credentials or from the end of the session. Needs no AWS."""
        kind = self.rules.problem(error)
        if not kind:
            return
        record = self.local_session()
        left = self.rules.minutes_between(now(), moment(record["ends"])) if record else None
        again = "Nothing was lost: repeat the same command. If it says that another operation is running, use unlock first."
        if left is not None and left <= 0:
            cause = (f"The Academy session ended at {record['ends']}. Start the lab again, copy its new credentials and record the new "
                     "session.")
        elif kind == "denied":
            cause = ("AWS denies these credentials. The lab was probably stopped before its time" + (
                f" ({left} minutes were left)" if left else "") + ". Check it in the lab page.")
        else:
            cause = f"The AWS credentials of account {self.account} are missing or expired" + (
                f", but the session has {left} minutes left. Copy them again from the lab page." if left else
                ". Copy them again from the lab page, and check there that the session continues.")
        raise SystemExit(f"{cause} {again}")

    def probe(self):
        """After a failed Terraform command, whose output is not captured."""
        self.aws("s3api", "head-bucket", "--bucket", self.state_bucket, raw=True, check=False)

    def local_session(self):
        file = self.work / "session.json"
        return json.loads(file.read_bytes()) if file.is_file() else None

    def session(self):
        """The newest record, of this computer or of another one. The workflows read the copy in S3."""
        key, local = f"bootstrap/{self.environment}-session.json", self.local_session()
        stored = self.stored(key)
        shared = json.loads(stored) if stored else None
        if local and (not shared or moment(local["recorded"]) > moment(shared["recorded"])):
            self.aws("s3", "cp", "-", f"s3://{self.state_bucket}/{key}", "--sse", "AES256", "--only-show-errors",
                     data=json.dumps(local).encode(), raw=True)
            return local
        if shared and shared["recorded"] != (local or {}).get("recorded"):
            self.keep_session(shared)
        return shared

    def keep_session(self, record):
        self.work.mkdir(parents=True, exist_ok=True)
        (self.work / "session.json").write_text(json.dumps(record), encoding="utf-8")

    def remaining(self):
        """Minutes until the end of the session, without the reserve. An unknown or finished session allows nothing."""
        record = self.session()
        left = self.rules.minutes_between(now(), moment(record["ends"])) if record else 0
        if left <= 0:
            reason = f"the recorded session ended at {record['ends']}" if record else "the end of the Academy session is not recorded"
            self.decide("session", False, reason)
            raise SystemExit(f"This cannot continue, because {reason}. Copy the remaining time of the lab page:\n  python "
                             f"scripts/clean_account.py session --environment {self.environment} --account {self.account} --remaining HH:MM")
        return left - record["reserve"]

    def estimate(self, *steps):
        return self.rules.estimate(self.state.get("timings", []), *steps)

    def teardown_minutes(self):
        return self.estimate("stop", "backup", "destroy")

    def enough(self, operation, needed):
        left = self.remaining()
        return self.decide(operation, left >= needed, f"{left} usable minutes left and about {needed} needed")

    def decide(self, operation, allowed, reason):
        """Every decision of a guard is printed and kept with its time. A refusal also reaches the operator."""
        row = {"time": now().isoformat(timespec="seconds"), "operation": operation, "allowed": allowed, "reason": reason}
        print(f"{row['time']} guard {operation}: {'allowed' if allowed else 'BLOCKED'}, {reason}", flush=True)
        self.work.mkdir(parents=True, exist_ok=True)
        with (self.work / "guards.log").open("a", encoding="utf-8") as log:
            log.write(json.dumps(row) + "\n")
        if not allowed:
            self.alert(f"{self.environment.upper()}: {operation} was blocked, {reason}")
        return allowed

    def alert(self, text):
        """Bell, and optionally an https webhook of the operator (for example n8n or a chat). It never stops an operation."""
        print(f"\a{text}", flush=True)
        address = os.environ.get("HUELLAMAP_ALERT_WEBHOOK", "")
        if address.startswith("https://"):
            try:
                with urllib.request.urlopen(urllib.request.Request(address, json.dumps({"text": text}).encode(), {
                        "Content-Type": "application/json"}), timeout=10):
                    pass
            except (OSError, ValueError):
                print("The alert could not be sent to the webhook")

    def record_session(self, remaining, ends, reserve):
        end = self.rules.end_of_session(now(), remaining, ends)
        record = {"ends": end.isoformat(timespec="seconds"), "recorded": now().isoformat(timespec="microseconds"), "reserve": reserve}
        # First on this computer, so an expired credential does not lose it.
        self.keep_session(record)
        self.preflight()
        if self.aws("s3api", "head-bucket", "--bucket", self.state_bucket, check=False, raw=True) is not None:
            self.load()
            self.session()
        self.keep_session({**record, "teardown": self.teardown_minutes()})

    def show_session(self):
        """Without AWS: it must also work when the credentials do not."""
        record = self.local_session()
        if not record:
            raise SystemExit("This computer has no recorded session. Use --remaining HH:MM")
        left, needed = self.rules.minutes_between(now(), moment(record["ends"])), record.get("teardown", self.teardown_minutes()) + record["reserve"]
        limit = moment(record["ends"]) - datetime.timedelta(minutes=needed)
        print(f"Session until {record['ends']}: {max(left, 0)} minutes left. Start \"down\" before {limit.isoformat(timespec='minutes')} "
              f"(about {needed} minutes with the reserve)", flush=True)
        return self.rules.warnings(left, needed)

    def watch_session(self):
        last = None
        while True:
            warning = self.show_session()
            if warning and warning[0] != last:
                last = warning[0]
                self.alert(warning[1])
            if last == 0:
                return
            time.sleep(60)

    def preflight(self, *programs):
        for program in ("aws", *programs):
            if not shutil.which(program):
                raise SystemExit(f"{program} is not installed")
        identity = self.aws("sts", "get-caller-identity", check=False)
        if identity is None:
            raise SystemExit("AWS does not answer. Check the connection and repeat the same command. Nothing was lost.")
        if identity["Account"] != self.account:
            raise SystemExit(f"These credentials belong to account {identity['Account']}, not to {self.account}.\n"
                             f"If the account was replaced, repeat the command with --account {identity['Account']}. "
                             "It starts a separate installation and does not touch the previous one.")

    def bucket(self, name, versions=False):
        """Create a private bucket. Terraform cannot do it in AWS Academy (see clean-platform/photos.tf)."""
        if self.aws("s3api", "head-bucket", "--bucket", name, "--expected-bucket-owner", self.account, check=False) is None:
            location = () if self.region == "us-east-1" else (
                "--create-bucket-configuration", f"LocationConstraint={self.region}")
            self.aws("s3api", "create-bucket", "--bucket", name, *location)
            self.aws("s3api", "wait", "bucket-exists", "--bucket", name)
            print(f"Created bucket {name}")
        self.aws("s3api", "put-public-access-block", "--bucket", name, "--public-access-block-configuration",
                 "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true")
        if versions:
            self.aws("s3api", "put-bucket-versioning", "--bucket", name, "--versioning-configuration", "Status=Enabled")

    def stored(self, key):
        """Content of an object of the state bucket, or None. Any other error must not look like a missing object."""
        rows = self.aws("s3api", "list-objects-v2", "--bucket", self.state_bucket, "--prefix", key).get("Contents", [])
        return self.aws("s3", "cp", f"s3://{self.state_bucket}/{key}", "-", "--only-show-errors", raw=True) \
            if any(row["Key"] == key for row in rows) else None

    def load(self):
        """No progress file means a new installation."""
        self.state = json.loads(self.stored(f"bootstrap/{self.environment}.json") or b"{}")
        return self.state

    def save(self, **changes):
        self.state.update(changes)
        self.aws("s3", "cp", "-", f"s3://{self.state_bucket}/bootstrap/{self.environment}.json", "--sse", "AES256",
                 "--only-show-errors", data=json.dumps(self.state, indent=2, sort_keys=True).encode(), raw=True)

    @contextlib.contextmanager
    def step(self, name):
        if self.building and not self.enough(f"up, step {name}", self.teardown_minutes()):
            raise SystemExit("The reconstruction stopped here, because continuing would leave no time to destroy it. Use \"down\" now, or "
                             "\"contain\" if it refuses. With a new session, \"up\" continues.")
        began = time.monotonic()
        yield
        self.steps[name] = round((time.monotonic() - began) / 60, 1)

    def attempt(self, operation):
        if (self.state.get("attempt") or {}).get("operation") != operation:
            self.save(attempt={"operation": operation, "began": now().isoformat(timespec="seconds")})

    def timing(self, operation):
        """Durations of the last runs. They stay in the progress file."""
        minutes = round((time.monotonic() - self.began) / 60, 1)
        # An interrupted run continues in another process, so its real duration starts with the first attempt.
        first = self.state.get("attempt") or {}
        if first.get("operation") == operation:
            minutes = max(minutes, round((now() - moment(first["began"])).total_seconds() / 60, 1))
        self.save(attempt=None, timings=[*self.state.get("timings", []), {
            "operation": operation, "finished": now().isoformat(timespec="seconds"), "minutes": minutes, "steps": self.steps}][-10:])
        print(f"{operation}: {minutes} minutes ({', '.join(f'{name} {value}' for name, value in self.steps.items())})")

    # --- Lock --------------------------------------------------------------------------------------------------------
    @property
    def lock(self):
        return f"bootstrap/{self.environment}.lock"

    def lock_holder(self):
        return json.loads(self.stored(self.lock) or b"null")

    @contextlib.contextmanager
    def exclusive(self, operation):
        """One operation at a time, and none together with a deployment. The workflows check the same lock ("ready").

        The lock is taken before looking for deployments, and a workflow is visible in GitHub before it looks for the lock.
        One of the two always sees the other."""
        if not self.disposable:
            yield
            return
        with tempfile.TemporaryDirectory() as folder:
            body = Path(folder) / "lock.json"
            body.write_text(json.dumps({"operation": operation, "started": now().isoformat(timespec="seconds")}), encoding="utf-8")
            # S3 only creates the object if it does not exist.
            created = self.aws("s3api", "put-object", "--bucket", self.state_bucket, "--key", self.lock, "--body", str(body),
                               "--if-none-match", "*", check=False)
        if created is None:
            holder = self.lock_holder()
            raise SystemExit("The lock could not be created" if not holder else
                             f"\"{holder['operation']}\" is running since {holder['started']}. If that computer stopped, use the "
                             "unlock command and then repeat the interrupted operation.")
        try:
            self.no_deployments(operation)
            self.locked = True
            yield
        finally:
            self.locked = False
            try:
                self.aws("s3api", "delete-object", "--bucket", self.state_bucket, "--key", self.lock, raw=True)
            except SystemExit:
                # The first error is the one that matters.
                print("WARNING: the lock could not be removed. With new credentials, use the unlock command before repeating this one.")

    def repository(self):
        origin = execute(["git", "-C", str(ROOT), "remote", "get-url", "origin"]).stdout.decode()
        repository = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(\.git)?\s*$", origin)
        if not repository:
            raise SystemExit("The origin of this repository is not in GitHub, so the running deployments are unknown")
        return repository[1]

    @staticmethod
    def gh(*args):
        return execute(["gh", *args]).stdout.decode()

    def no_deployments(self, operation):
        repository = self.repository()
        try:
            runs = script("disposable").running_deployments(self.gh, repository)
        except SystemExit as error:
            if operation != "contain":
                raise
            # It only stops things, so a deployment could fail but nothing is lost. Waiting would cost money.
            print(f"WARNING: the running deployments are unknown ({error})")
            return
        if runs:
            raise SystemExit("A deployment is running or waits for an approval. Finish or cancel it first:\n  " + "\n  ".join(runs))

    def ready(self, minutes=0):
        """For the workflows: they must not deploy to an environment that is down or that somebody is changing, nor use the time
        that a teardown needs."""
        holder, lifecycle = self.lock_holder(), self.state.get("lifecycle", "not separated yet")
        if holder:
            raise SystemExit(f"\"{holder['operation']}\" is running since {holder['started']}. Do not deploy now.")
        if lifecycle != "up":
            raise SystemExit(f"{self.environment.upper()} is not running ({lifecycle}). Rebuild it with \"up\" before deploying.")
        if not self.enough("deployment", minutes + self.teardown_minutes()):
            raise SystemExit("There is not enough session time for this deployment and a verified teardown. Deploy in the next session.")
        print(f"{self.environment.upper()} is running and nobody is changing it")

    def parameters(self, names, since=None):
        """Names that exist, or that were written after a moment. The values are not requested."""
        found = self.aws("ssm", "describe-parameters", "--parameter-filters", json.dumps(
            [{"Key": "Name", "Option": "Equals", "Values": [self.prefix + name for name in names]}]))["Parameters"]
        return {row["Name"].removeprefix(self.prefix) for row in found if not since or moment(row["LastModifiedDate"]) >= since}

    def wait_for_parameters(self, names, source, minutes=25, since=None):
        deadline = time.monotonic() + minutes * 60
        while missing := set(names) - self.parameters(names, since):
            if time.monotonic() > deadline:
                raise SystemExit(f"{source} did not publish {', '.join(sorted(missing))}. Read its log through Session "
                                 "Manager and repeat the command.")
            time.sleep(15)

    # --- Terraform ---------------------------------------------------------------------------------------------------
    def terraform(self, *args, show=False, check=True, layer="platform"):
        stack, data = (STACK, "terraform") if layer == "platform" else (PERSISTENT_STACK, "terraform-persistent")
        return execute(["terraform", f"-chdir={stack}", *args], show=show, check=check,
                       env={"TF_DATA_DIR": str(self.work / data), "TF_IN_AUTOMATION": "1"})

    def init(self, layer=None, suffix=""):
        """Both states of a separated environment, or one of them. The suffix selects a copy for a rehearsal."""
        if layer is None:
            self.init("platform")
            if self.state.get("persistent"):
                self.init("persistent")
            return
        self.work.mkdir(parents=True, exist_ok=True)
        backend = self.work / f"backend{'' if layer == 'platform' else '-persistent'}.hcl"
        backend.write_text("".join(f"{name} = {json.dumps(value)}\n" for name, value in {
            "bucket": self.state_bucket, "key": self.state_key(layer, suffix), "region": self.region,
            "encrypt": True, "use_lockfile": True, "allowed_account_ids": [self.account]}.items()), encoding="utf-8")
        self.terraform("init", "-input=false", "-reconfigure", f"-backend-config={backend}", layer=layer)
        if self.locked and not suffix:
            self.repair_state(layer)

    def repair_state(self, layer):
        """What a Terraform command leaves when its credentials expire: its lock, and the state that it could not upload.
        This process has the lock of the environment and no deployment is running, so nobody else is using them."""
        lock = self.stored(self.state_key(layer) + ".tflock")
        if lock:
            holder = json.loads(lock)
            self.confirm(f"An interrupted Terraform command left the lock of the {layer} state ({holder.get('Who')}, {holder.get('Created')}). "
                         "Remove it?")
            self.terraform("force-unlock", "-force", holder["ID"], layer=layer)
        file = (STACK if layer == "platform" else PERSISTENT_STACK) / "errored.tfstate"
        if file.is_file():
            # Without it, Terraform would create again the resources that it had already created.
            saved, remote = json.loads(file.read_bytes()), json.loads(self.terraform("state", "pull", layer=layer).stdout or b"{}")
            if saved.get("lineage") != remote.get("lineage"):
                raise SystemExit(f"{file} belongs to another environment or to a first installation. Review it by hand before continuing")
            if saved["serial"] > remote["serial"]:
                self.terraform("state", "push", str(file), layer=layer)
                print(f"Recovered the {layer} state of the interrupted command")
            file.replace(self.work / f"errored-{layer}-{saved['serial']}.tfstate")

    def state_key(self, layer, suffix=""):
        name = f"{self.environment}{suffix}"
        # An installation from before the separation can still make a backup or be contained.
        separated = self.disposable and bool(self.splitting or self.state.get("persistent") or not self.state.get("stage"))
        return platform_key(name, separated) if layer == "platform" else f"clean-{layer}/{name}.tfstate"

    def fenced(self):
        """True if the old path has the fence, and False if it is empty. A real state there means that old code can still work."""
        content = self.stored(platform_key(self.environment, False))
        if content and json.loads(content) != FENCE:
            raise SystemExit("The old state path of QA holds a real Terraform state. Use the split command first. If it was already "
                             "used, an older workflow wrote it: do not continue, and review that state by hand")
        return bool(content)

    def fence(self):
        """Close the old state path to the workflows that do not know the separation."""
        self.aws("s3", "cp", "-", f"s3://{self.state_bucket}/{platform_key(self.environment, False)}", "--sse", "AES256",
                 "--only-show-errors", data=json.dumps(FENCE, indent=2).encode(), raw=True)
        if not self.fenced():
            raise SystemExit("The old state path could not be closed")
        print("The old state path is closed: the workflows without the separation cannot plan or apply")

    def plan_document(self, values, *options, layer="platform"):
        """The saved plan as JSON, or None without changes."""
        file = self.work / "variables.tfvars.json"
        file.write_text(json.dumps(values, indent=2), encoding="utf-8")
        result = self.terraform("plan", "-input=false", "-no-color", "-lock-timeout=120s", "-detailed-exitcode",
                                f"-var-file={file}", f"-out={self.work / 'plan'}", *options, check=False, layer=layer)
        if result.returncode not in (0, 2):
            self.explain(result.stderr.decode(errors="replace"))
            raise SystemExit("Terraform plan failed:\n" + result.stderr.decode(errors="replace")[-3000:])
        if result.returncode == 0:
            return None
        return json.loads(self.terraform("show", "-json", str(self.work / "plan"), layer=layer).stdout)

    def variables(self, stage):
        return variables(self.settings, self.environment, self.account, self.state, stage)

    def plan(self, stage):
        document = self.plan_document(self.variables(stage))
        if document is None:
            return []
        # A plan can also change only its outputs; that must be applied too.
        return [change for change in document.get("resource_changes", [])
                if change["change"]["actions"] not in (["no-op"], ["read"])] or [{"address": "outputs", "type": "", "change": {"actions": ["update"]}}]

    def confirm(self, question):
        if not self.yes and input(f"{question} [y/N] ").strip().lower() != "y":
            raise SystemExit("Nothing was applied. Repeat the command to continue.")

    def apply_plan(self, layer="platform", check=True):
        result = self.terraform("apply", "-input=false", "-no-color", "-lock-timeout=120s", str(self.work / "plan"),
                                show=True, layer=layer, check=False)
        if result.returncode:
            self.probe()
            if check:
                raise SystemExit("terraform apply failed. Read its message above and repeat the command: it continues from here")
        return result

    def apply(self, stage):
        """Apply a stage, or the furthest one reached: going back would delete services."""
        if STAGES.index(self.state.get("stage", STAGES[0])) > STAGES.index(stage):
            stage = self.state["stage"]
        self.save(stage=stage)
        changes = self.plan(stage)
        if not changes:
            print(f"{stage}: no changes")
            return
        removed = [change for change in changes if "delete" in change["change"]["actions"]]
        # In a separated environment none of the persistent types may even appear here.
        kept = PROTECTED | (script("disposable").PERSISTENT if self.state.get("persistent") else set())
        refused = [change["address"] for change in removed if change["type"] in kept]
        if refused:
            raise SystemExit("The plan would delete or replace protected resources, so it was not applied: " + ", ".join(refused))
        print(f"{stage}: {len(changes)} changes in the {self.environment} account {self.account}; {len(removed)} removed or replaced"
              + "".join(f"\n  - {change['address']}" for change in removed), flush=True)
        self.confirm("Apply them?")
        self.apply_plan()

    def apply_persistent(self):
        """Resources that survive a teardown. Nothing here may ever be deleted or replaced."""
        self.init("persistent")
        document = self.plan_document(persistent_variables(self.settings, self.environment, self.account, self.state), layer="persistent")
        if document:
            changes = script("disposable").changes(document)
            refused = [change["address"] for change in changes if "delete" in change["change"]["actions"]]
            if refused:
                raise SystemExit("The plan would delete or replace persistent resources, so it was not applied: " + ", ".join(refused))
            print(f"persistent: {len(changes)} changes in the {self.environment} account {self.account}", flush=True)
            self.confirm("Apply them?")
            self.apply_plan("persistent")
        self.save(persistent=self.outputs("persistent")["persistent"])

    def outputs(self, layer=None):
        """Outputs of one state, or of both: the certificate of a separated environment is in the persistent one."""
        if layer is None:
            return {**self.outputs("platform"), **(self.outputs("persistent") if self.state.get("persistent") else {})}
        return {name: item["value"] for name, item in json.loads(self.terraform("output", "-json", layer=layer).stdout).items()}

    # --- Images ------------------------------------------------------------------------------------------------------
    def value(self, name):
        return self.aws("ssm", "get-parameter", "--name", self.prefix + name, "--with-decryption")["Parameter"]["Value"]

    def sealed(self):
        """Manifest of the active release that the workflows sealed, or None if this account never had one."""
        if not self.parameters([f"{RELEASES}/active"]):
            return None
        active = self.value(f"{RELEASES}/active")
        if not self.parameters([f"{RELEASES}/{active}"]):
            raise SystemExit(f"The active release {active} has no manifest")
        manifest = json.loads(self.value(f"{RELEASES}/{active}"))
        entries = [*manifest.get("services", []), *manifest.get("projections", []), manifest.get("web") or {}]
        if (manifest.get("release_id") != active or manifest.get("environment") != self.environment
                or manifest.get("validated") is not True
                or manifest.get("deployment_target", {}).get("account_id") != self.account
                or not complete_release([row.get("name", "") for row in entries], "web")
                or any(row["repository"] != f"{self.project}/{row['name']}" or
                       not re.fullmatch(r"sha256:[a-f0-9]{64}", row["digest"]) for row in entries)):
            raise SystemExit(f"The manifest of {active} is not a validated release of this account")
        return manifest

    def use_sealed(self, candidate=None):
        """The sealed release decides the images. The progress file can be older, because the workflows do not write it."""
        manifest = self.sealed()
        if not manifest:
            return False
        if candidate:
            same_release(candidate, manifest)
        images = {row["name"]: row["digest"] for row in (*manifest["services"], *manifest["projections"], manifest["web"])}
        renewer = self.state.get("images", {}).get("storage-renewer")
        if not renewer:
            raise SystemExit("The progress file has no storage-renewer image")
        images["storage-renewer"] = renewer
        for name, digest in images.items():
            if not self.aws("ecr", "batch-get-image", "--repository-name", f"{self.project}/{name}",
                            "--image-ids", f"imageDigest={digest}").get("images"):
                raise SystemExit(f"{name}: the registry does not hold the sealed image {digest}")
        if missing := [name for name in enabled(self.state) if f"{name}-service" not in images]:
            raise SystemExit(f"The sealed release {manifest['release_id']} has no image of: {', '.join(missing)}. Seal a release that has them, "
                             "or turn them off with the integration command")
        if images != self.state["images"] or self.state.get("release") != manifest["source_commit"]:
            self.save(images=images, release=manifest["source_commit"])
        print(f"Sealed release: {manifest['release_id']}")
        return True

    def pushed(self, repository, tag):
        """Digest of an image of the registry, and the digest of its content."""
        def get(reference):
            found = self.aws("ecr", "batch-get-image", "--repository-name", f"{self.project}/{repository}", "--image-ids", reference)
            return found["images"][0] if found.get("images") else None

        image = get(f"imageTag={tag}")
        if image is None:
            return None, None
        manifest = json.loads(image["imageManifest"])
        if "manifests" in manifest:
            child = next(item["digest"] for item in manifest["manifests"] if item.get("platform", {}).get("architecture") == "amd64")
            manifest = json.loads(get(f"imageDigest={child}")["imageManifest"])
        return image["imageId"]["imageDigest"], manifest["config"]["digest"]

    def publish(self, release):
        """Copy the verified release to the registry of this account. Images that are already there are kept."""
        release = Path(release).resolve()
        candidate = script("candidate-evidence").verify_archives(release)
        if not complete_release(list(candidate["images"])) or not candidate["frontend"]:
            raise SystemExit("The release must contain the four services and the web")
        wanted = (*SERVICES, *(f"{name}-service" for name in enabled(self.state)))
        if missing := sorted(set(wanted) - set(candidate["images"])):
            raise SystemExit(f"The release has no image of: {', '.join(missing)}")
        web, broker = ROOT / "infrastructure/web", ROOT / "infrastructure/storage-broker"

        def load(service):
            def action(tag):
                output = execute(["docker", "load", "-i", str(release / "images" / f"{service}.tar")]).stdout.decode()
                execute(["docker", "tag", output.strip().splitlines()[-1].split(": ", 1)[1], tag])
            return action

        def build_renewer(tag):
            execute(["docker", "build", "-q", "--platform", "linux/amd64", "--provenance=false", "-t", tag,
                     "-f", str(broker / "renewal.Dockerfile"), str(broker)])

        def inputs(*paths, extra=""):
            content = b"".join(path.read_bytes().replace(b"\r\n", b"\n") for path in paths)
            return hashlib.sha256(extra.encode() + content).hexdigest()

        # repository: (what identifies its content, how to prepare it, approved content)
        work = {service: (entry["archive_sha256"], load(service), entry["image_id"])
                for service, entry in candidate["images"].items() if service in wanted}
        work["web"] = (inputs(web / "Dockerfile", web / "default.conf.template", extra=candidate["frontend"]["sha256"]),
                       lambda tag: script("web_image").build(release, tag), None)
        work["storage-renewer"] = (inputs(*(broker / name for name in (
            "renewal.Dockerfile", "client_certificate.py", "renew_task_identity.py"))), build_renewer, None)

        registry = f"{self.account}.dkr.ecr.{self.region}.amazonaws.com"
        token = self.aws("ecr", "get-authorization-token")["authorizationData"][0]["authorizationToken"]
        execute(["docker", "login", "--username", "AWS", "--password-stdin", registry],
                data=base64.b64decode(token).split(b":", 1)[1])
        images = {}
        try:
            for repository, (key, prepare, expected) in work.items():
                tag = f"release-{key[:24]}"
                digest, content = self.pushed(repository, tag)
                if digest is None:
                    target = f"{registry}/{self.project}/{repository}:{tag}"
                    prepare(target)
                    execute(["docker", "push", "-q", target])
                    digest, content = self.pushed(repository, tag)
                    print(f"{repository}: copied")
                if digest is None or (expected and content != expected):
                    raise SystemExit(f"{repository}: the registry does not hold the approved image")
                images[repository] = digest
        finally:
            execute(["docker", "logout", registry], check=False)
        return images, candidate["head_sha"]

    # --- Data --------------------------------------------------------------------------------------------------------
    def secrets(self, vault):
        arguments = ["--environment", self.environment, "--expected-account", self.account, "--region", self.region, "--apply"]
        if vault:
            # The restored n8n database can only be read with its original key. The other two belong to third parties.
            # Every other secret and certificate is new in each account.
            for name, original in ((N8N_KEY, vault.n8n_key()), *((name, vault.parameter(name)) for name in (GROQ_KEY, DNS_TOKEN))):
                if original is None or self.parameters([name]):
                    continue
                with tempfile.TemporaryDirectory() as folder:
                    path = Path(folder) / "parameter.json"
                    private_file(path, json.dumps({
                        "Name": self.prefix + name, "Type": "SecureString", "Value": original}).encode())
                    self.aws("ssm", "put-parameter", "--cli-input-json", f"file://{path}")
            arguments.append("--restored-n8n")
        if self.state.get("integration"):
            arguments.append("--integration")
        if self.environment == "qa" and self.settings["qa"].get("observability") is True:
            arguments.append("--observability")
        script("bootstrap-secrets").main(arguments)

    def protect(self, bucket, encryption, *statements, days=None):
        """Same protection as database-restore.tf, without a Terraform run."""
        arn = f"arn:aws:s3:::{bucket}"
        rule = {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": encryption}, "BucketKeyEnabled": encryption == "aws:kms"}
        self.aws("s3api", "put-bucket-encryption", "--bucket", bucket, "--server-side-encryption-configuration",
                 json.dumps({"Rules": [rule]}), raw=True)
        if days:
            # Safety net if the operator's computer stops before the verified cleanup.
            self.aws("s3api", "put-bucket-lifecycle-configuration", "--bucket", bucket, "--lifecycle-configuration", json.dumps(
                {"Rules": [{"ID": "expire", "Status": "Enabled", "Filter": {}, "Expiration": {"Days": days},
                            "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": days}}]}), raw=True)
        denied = [("s3:*", [arn, f"{arn}/*"], {"Bool": {"aws:SecureTransport": "false"}}), *(
            ("s3:GetObject", f"{arn}/*", condition) for condition in statements)]
        self.aws("s3api", "put-bucket-policy", "--bucket", bucket, "--policy", json.dumps({"Version": "2012-10-17", "Statement": [
            {"Effect": "Deny", "Principal": "*", "Action": action, "Resource": resource, "Condition": condition}
            for action, resource, condition in denied]}), raw=True)

    def transfer_storage(self, enabled):
        """Temporary bucket of a restore or a backup."""
        if enabled:
            self.bucket(self.transfer)
            self.save(transfer_storage=True)
            # In AWS Academy every host shares LabRole, so only signed addresses of up to 15 minutes can read.
            self.protect(self.transfer, "aws:kms", {"StringNotEquals": {"s3:authType": "REST-QUERY-STRING"}},
                         {"NumericGreaterThan": {"s3:signatureAge": "900000"}}, days=1)
            script("run-database-bootstrap").check_storage(self.region, self.transfer)
        elif self.state.get("transfer_storage"):
            if self.aws("s3api", "head-bucket", "--bucket", self.transfer, check=False) is None:
                # An interrupted run had already deleted it.
                self.save(transfer_storage=False)
                return
            script("run-database-bootstrap").clean(self.region, self.transfer)
            self.aws("s3api", "delete-bucket", "--bucket", self.transfer, raw=True)
            self.save(transfer_storage=False)
            print("Temporary storage deleted")

    def read_databases(self, names, dump=True, quiet=False):
        """Run the backup task with the current scripts. It returns the dumps and the inventory of each database."""
        config, launcher = self.outputs()["database_bootstrap"], script("run-database-bootstrap")
        key = f"backup/{secrets.token_hex(16)}.tar"
        credentials = json.loads(execute(["aws", "configure", "export-credentials", "--format", "process"]).stdout)

        def text(name):
            return (JOBS / name).read_text(encoding="utf-8").replace("\r\n", "\n")

        overrides = [
            {"name": "dump", "command": [text("backup.sh")], "environment": [
                {"name": "DATABASES", "value": " ".join(names)}, {"name": "DUMP", "value": str(int(dump))},
                {"name": "QUIET", "value": str(int(quiet))}]},
            {"name": "upload", "command": [text("send.py")], "environment": [
                {"name": "UPLOAD", "value": presign(self.region, self.transfer, key, credentials)}]}]
        if len(json.dumps({"containerOverrides": overrides})) > 8192:
            raise SystemExit("The backup task needs more than the 8192 characters that ECS accepts")
        launcher.run_task(config, config["backup_task"], ("fetch", "dump", "upload"), 900, overrides)
        address = self.aws("s3", "presign", f"s3://{self.transfer}/{key}", "--expires-in", "900", raw=True)
        try:
            with urllib.request.urlopen(address.decode().strip(), timeout=300) as response:
                archive = response.read()
        except OSError as error:
            raise SystemExit(f"The download of the backup failed: {type(error).__name__}") from None
        dumps, inventory = unpack(archive)
        if set(inventory) != set(names) or set(dumps) != (set(names) if dump else set()) or \
                not all(data.startswith(b"PGDMP") for data in dumps.values()):
            raise SystemExit("The backup archive does not contain every database")
        return dumps, inventory

    def databases(self, vault):
        launcher = script("run-database-bootstrap")
        if not vault:
            if self.state.get("recovery") and not self.state["recovery"].get("verified"):
                self.compare_recovery()
            launcher.run(self.outputs()["database_bootstrap"], [], 900)
            print("Databases ready")
            return
        self.transfer_storage(True)
        try:
            with tempfile.TemporaryDirectory() as folder:
                config = Path(folder) / "config.json"
                config.write_text(json.dumps({**self.outputs()["database_bootstrap"], "transfer_bucket": self.transfer}),
                                  encoding="utf-8")
                arguments = ["--config", str(config), "--expected-account", self.account]
                restored = (*DATABASES, *(name for name in integration_databases(self.state)
                                          if f"db/{name}.dump" in vault.names("db")))
                for name in restored:
                    path = Path(folder) / f"{name}.dump"
                    private_file(path, vault.read(f"db/{name}.dump"))
                    arguments += ["--restore", f"{name}={path}"]
                launcher.main(arguments)
            expected = {name: tables for name, tables in (vault.inventory() or {}).items() if name in restored}
            if expected:
                wrong = differences(expected, self.read_databases(tuple(expected), dump=False)[1])
                if wrong:
                    raise SystemExit("The restored data does not match the backup: " + ", ".join(wrong[:10]))
                print(f"Restored data verified: {sum(map(len, expected.values()))} tables, 0 mismatches")
            else:
                print("This backup has no inventory, so the restored rows were not compared")
        finally:
            self.transfer_storage(False)
        self.restore_photos(vault)

    @staticmethod
    def photo_archive_name(key):
        return "s3-reports-v2/" + hashlib.sha256(key.encode("utf-8")).hexdigest()

    def restore_photos(self, vault):
        metadata_suffix = ".metadata.json"
        legacy = set(vault.names("s3-reports"))
        current = set(vault.names("s3-reports-v2"))
        images = {name for name in current if not name.endswith(metadata_suffix)}
        if current != images | {name + metadata_suffix for name in images}:
            raise SystemExit("The photo archive has incomplete metadata")
        mapping = {}
        for name in sorted(images | {name for name in legacy if not name.endswith(metadata_suffix)}):
            metadata = json.loads(vault.read(name + metadata_suffix))
            if name in images:
                key = metadata.get("Key")
                if not isinstance(key, str) or self.photo_archive_name(key) != name:
                    raise SystemExit("The photo archive key does not match its metadata")
            else:
                key = name.removeprefix("s3-reports/").replace("__", "/")
            if key in mapping:
                raise SystemExit("The photo archive contains duplicate destination keys")
            mapping[key] = (name, metadata["ContentType"])
        for key, (name, kind) in mapping.items():
            self.aws("s3", "cp", "-", f"s3://{self.photos}/{key}", "--content-type", kind, "--only-show-errors",
                     data=vault.read(name), raw=True)
        print(f"Photos restored: {len(mapping)}")

    def status_of_database(self):
        return self.aws("rds", "describe-db-instances", "--db-instance-identifier", self.database)["DBInstances"][0]["DBInstanceStatus"]

    def wait_for_database(self, wanted, minutes=30):
        deadline = time.monotonic() + minutes * 60
        while (status := self.status_of_database()) != wanted:
            if time.monotonic() > deadline:
                raise SystemExit(f"RDS is {status} instead of {wanted}. Check it before closing the session: it is billed while it runs")
            time.sleep(20)

    @contextlib.contextmanager
    def running_database(self, start, park=True):
        """A parked database runs only during the backup. The progress file remembers it if this computer stops.
        Before a teardown it stays running, because a stopped one cannot lose its deletion protection."""
        status = self.status_of_database()
        if status != "available" and not (start or self.state.get("database_started")):
            raise SystemExit(f"RDS is {status}. Use --start-database to start it for the backup and stop it at the end")
        if status == "stopping":
            self.wait_for_database("stopped")
            status = "stopped"
        if status == "stopped":
            self.save(database_started=True)
            self.aws("rds", "start-db-instance", "--db-instance-identifier", self.database)
            print("Starting RDS", flush=True)
        try:
            self.wait_for_database("available")
            yield
        except BaseException:
            park = True
            raise
        finally:
            if park and self.state.get("database_started"):
                self.wait_for_database("available")
                self.aws("rds", "stop-db-instance", "--db-instance-identifier", self.database)
                print("Stopping RDS", flush=True)
                self.wait_for_database("stopped")
                self.save(database_started=False)
                print("RDS is stopped. AWS starts it again after 7 days")

    def snapshots(self, stamp):
        """Encrypted copies inside the account: RDS, and the volume with Kafka, Elasticsearch and their certificates."""
        tags = [{"Key": "Name", "Value": f"{self.project}-{self.environment}-backup"}, {"Key": "Backup", "Value": stamp}]
        volumes = self.aws("ec2", "describe-volumes", "--filters", json.dumps(
            [{"Name": "tag:Name", "Values": [f"{self.project}-{self.environment}-data"]}]))["Volumes"]
        # The root disk of the host does not have this name, so only one volume can match.
        if len(volumes) != 1:
            raise SystemExit(f"Expected one data volume and found {len(volumes)}")
        database = f"{self.database}-{stamp.lower()}"
        self.aws("rds", "create-db-snapshot", "--db-instance-identifier", self.database, "--db-snapshot-identifier", database,
                 "--tags", json.dumps(tags))
        disk = self.aws("ec2", "create-snapshot", "--volume-id", volumes[0]["VolumeId"], "--tag-specifications", json.dumps(
            [{"ResourceType": "snapshot", "Tags": tags}]))["SnapshotId"]
        return database, disk

    def wait_for_snapshots(self, database, disk, minutes=30):
        deadline = time.monotonic() + minutes * 60
        while True:
            one = self.aws("rds", "describe-db-snapshots", "--db-snapshot-identifier", database)["DBSnapshots"][0]
            two = self.aws("ec2", "describe-snapshots", "--snapshot-ids", disk)["Snapshots"][0]
            if one["Status"] == "available" and two["State"] == "completed":
                break
            if "failed" in one["Status"] or two["State"] == "error" or time.monotonic() > deadline:
                raise SystemExit(f"The snapshots are not ready: RDS {one['Status']}, volume {two['State']}")
            time.sleep(15)
        if not (one["Encrypted"] and two["Encrypted"]):
            raise SystemExit("A snapshot is not encrypted")
        print(f"Snapshots ready: {database}, {disk}")

    def running_tasks(self):
        """Tasks that could still write while the backup is made, until AWS says that they are really STOPPED. A task that is shutting
        down no longer has the desired status RUNNING, but its containers still work, for example while its load balancer drains.

        STOPPED is final. ECS forgets a task about an hour later, and can still list it when it no longer describes it. So a task that this
        process saw STOPPED stays confirmed. One that it never saw STOPPED blocks, also when ECS answers MISSING."""
        names = {f"{self.names}-{name}" for name in ("identity-fargate", "reports", "bootstrap")}
        result = self.aws("ecs", "describe-clusters", "--clusters", *sorted(names))
        clusters = {row["clusterName"] for row in result["clusters"]}
        missing = {row["arn"].rsplit("/", 1)[-1] for row in result.get("failures", []) if row["reason"] == "MISSING"}
        if clusters & missing or clusters | missing != names or any(
                row["reason"] != "MISSING" for row in result.get("failures", [])):
            raise SystemExit("ECS cluster inventory could not be confirmed")
        for cluster in clusters:
            pending = self.unconfirmed_tasks.setdefault(cluster, set())
            for status in ("RUNNING", "STOPPED"):
                found = self.aws("ecs", "list-tasks", "--cluster", cluster, "--desired-status", status)["taskArns"]
                pending.update(found)
                if status == "RUNNING":
                    # It must never happen. If it does, the earlier answer is not trusted.
                    self.stopped_tasks.difference_update(found)
            tasks = sorted(pending - self.stopped_tasks)
            for first in range(0, len(tasks), 100):
                batch = set(tasks[first:first + 100])
                result = self.aws("ecs", "describe-tasks", "--cluster", cluster, "--tasks", *sorted(batch))
                failed = {row.get("arn") for row in result.get("failures", [])}
                rows = result["tasks"]
                observed = {row.get("taskArn") for row in rows}
                if len(observed) != len(rows) or not (observed | failed) <= batch:
                    raise SystemExit("ECS returned an inconsistent task inventory")
                self.stopped_tasks.update(row["taskArn"] for row in rows
                                          if row["lastStatus"] == "STOPPED" and row["taskArn"] not in failed)
            pending -= self.stopped_tasks
        return sum(map(len, self.unconfirmed_tasks.values()))

    def require_stopped_tasks(self):
        if pending := self.running_tasks():
            names = sorted(task.rsplit("/", 1)[-1] for tasks in self.unconfirmed_tasks.values() for task in tasks)
            raise SystemExit(f"Shutdown is unconfirmed for {pending} ECS tasks: {', '.join(names[:5])}")

    def backup_head(self, stamp, name):
        return self.aws("s3api", "head-object", "--bucket", self.backups, "--key", f"{stamp}/{name}",
                        "--checksum-mode", "ENABLED")

    def verify_backup_object(self, stamp, name, digest, versions, *, read=False):
        head = self.backup_head(stamp, name)
        version = head.get("VersionId")
        if versions is not None and (name not in versions or version != versions[name]):
            raise SystemExit(f"Backup object version changed: {name}")
        expected = base64.b64encode(bytes.fromhex(digest)).decode("ascii")
        if not read and head.get("ChecksumType") == "FULL_OBJECT" and head.get("ChecksumSHA256"):
            if head["ChecksumSHA256"] != expected:
                raise SystemExit(f"Backup object checksum mismatch: {name}")
            return None
        # Older and multipart objects may not have a full-object SHA-256 in HEAD.
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ciphertext"
            args = ("--version-id", version) if version is not None else ()
            downloaded = self.aws("s3api", "get-object", "--bucket", self.backups, "--key", f"{stamp}/{name}",
                                  "--checksum-mode", "ENABLED", *args, str(path))
            with path.open("rb") as stream:
                actual = hashlib.file_digest(stream, "sha256").hexdigest()
            if actual != digest or downloaded.get("VersionId") != version:
                raise SystemExit(f"Backup object checksum or version mismatch: {name}")
            if self.backup_head(stamp, name).get("VersionId") != version:
                raise SystemExit(f"Backup object version changed during verification: {name}")
            return path.read_bytes() if read else None

    def upload_backup(self, folder, stamp, manifest="backup.json"):
        """Durable copy that survives the teardown. The manifest goes last, so a copy without it is not complete."""
        self.bucket(self.backups)
        self.protect(self.backups, "AES256")
        target = f"s3://{self.backups}/{stamp}"
        # S3 checks the SHA-256 of every file before it accepts it.
        options = ("--sse", "AES256", "--checksum-algorithm", "SHA256", "--only-show-errors")
        self.aws("s3", "cp", str(folder), target, "--recursive", "--exclude", manifest, *options, raw=True)
        found = {row["Key"].removeprefix(f"{stamp}/"): row["Size"] for row in self.aws(
            "s3api", "list-objects-v2", "--bucket", self.backups, "--prefix", f"{stamp}/").get("Contents", [])}
        local = {path.relative_to(folder).as_posix(): path.stat().st_size for path in folder.rglob("*.gpg")}
        if found != local:
            raise SystemExit("The copy in S3 is not complete")
        self.aws("s3", "cp", str(folder / manifest), f"{target}/{manifest}", *options, raw=True)
        print(f"Copy in {target}")
        if manifest == "backup.json":
            names = sorted({*local, manifest})
            return dict(zip(names, each(lambda name: self.backup_head(stamp, name).get("VersionId"), names), strict=True))
        return None

    def expired_backups(self, keep):
        """Complete copies older than the newest ones. They are only reported: nothing is deleted here."""
        rows = self.aws("s3api", "list-objects-v2", "--bucket", self.backups).get("Contents", [])
        complete = sorted(row["Key"].split("/")[0] for row in rows if row["Key"].endswith("/backup.json"))
        return complete[:-keep]

    def backup(self, output, start=False, keep=3, park=True):
        output = outside_repository(output)
        if self.state.get("lifecycle") == "down":
            raise SystemExit(f"The environment is down. Its last verified backup is {self.state['recovery']['stamp']}")
        if STAGES.index(self.state.get("stage", STAGES[0])) < STAGES.index("data"):
            raise SystemExit("This account has no databases to back up yet")
        self.require_stopped_tasks()
        vault, release = Vault(output), self.sealed()
        created = now()
        stamp, began = created.strftime("%Y%m%dT%H%M%SZ"), time.monotonic()
        with self.running_database(start, park):
            self.require_stopped_tasks()
            try:
                self.transfer_storage(True)
                # Without services, it also refuses any other session in the databases.
                dumps, inventory = self.read_databases((*DATABASES, *PROJECTIONS, *self.state.get("extra_databases", ())), quiet=True)
            finally:
                self.transfer_storage(False)
            # After the check of the sessions, so the snapshot and the dumps have the same rows.
            self.require_stopped_tasks()
            snapshots = self.snapshots(stamp)
            self.wait_for_snapshots(*snapshots)
            self.require_stopped_tasks()
        for name, data in dumps.items():
            vault.write(f"db/{name}.dump", data)
        vault.write("inventory.json", json.dumps(inventory).encode())

        photos = [row for row in self.aws("s3api", "list-objects-v2", "--bucket", self.photos).get("Contents", [])
                  if not row["Key"].startswith(NOT_PHOTOS)]
        photo_names = {self.photo_archive_name(photo["Key"]) for photo in photos}
        if len(photo_names) != len(photos):
            raise SystemExit("The photo inventory contains duplicate archive names")

        def download(photo):
            kind = self.aws("s3api", "head-object", "--bucket", self.photos, "--key", photo["Key"])["ContentType"]
            data = self.aws("s3", "cp", f"s3://{self.photos}/{photo['Key']}", "-", "--only-show-errors", raw=True)
            tag = photo.get("ETag", "").strip('"')
            # The ETag of an object sent in one part is its MD5.
            if len(data) != photo["Size"] or (re.fullmatch(r"[a-f0-9]{32}", tag) and hashlib.md5(data).hexdigest() != tag):
                raise SystemExit("A photo was not downloaded completely")
            return kind, data

        # Only the downloads are simultaneous. Each photo is encrypted and read again here, one by one.
        for photo, (kind, data) in zip(photos, each(download, photos), strict=True):
            name = self.photo_archive_name(photo["Key"])
            vault.write(name, data)
            vault.write(f"{name}.metadata.json", json.dumps({"Key": photo["Key"], "ContentType": kind}).encode())

        rows = self.aws("ssm", "get-parameters-by-path", "--path", self.prefix, "--recursive", "--with-decryption")["Parameters"]
        vault.write("ssm/parameters.json", json.dumps(
            [{name: row[name] for name in ("Name", "Type", "Value")} for row in rows]).encode())
        states = [row["Key"] for row in self.aws("s3api", "list-objects-v2", "--bucket", self.state_bucket).get("Contents", [])
                  if not row["Key"].endswith((".tflock", ".lock", "-session.json"))]
        for key in states:
            vault.write("tfstate/" + key.replace("/", "__"),
                        self.aws("s3", "cp", f"s3://{self.state_bucket}/{key}", "-", "--only-show-errors", raw=True))
        if self.state.get("certificate_arn"):
            # AWS never gives the key of this certificate. The account keeps it, and a new account requests another one.
            certificate = self.aws("acm", "describe-certificate", "--certificate-arn", self.state["certificate_arn"])["Certificate"]
            vault.write("certificate.json", json.dumps(certificate).encode())
        vault.seal({"environment": self.environment, "photos": len(photos), "parameters": len(rows),
                    "release": release["release_id"] if release else self.state.get("release"),
                    "snapshots": {"database": snapshots[0], "volume": snapshots[1]},
                    "databases": {name: {"tables": len(tables), "rows": sum(count for count, _ in tables.values())}
                                  for name, tables in inventory.items()},
                    "quiesced": True, "created": created.isoformat(timespec="seconds")})
        vault.verify()
        self.require_stopped_tasks()
        versions = self.upload_backup(output, stamp)
        minutes = (time.monotonic() - began) / 60
        print(f"Backup verified in {output}: {len(dumps)} databases, {len(photos)} photos, {len(rows)} parameters and "
              f"{len(states)} state files, in {minutes:.1f} minutes.\n"
              "Keep the passphrase in another place: without it the backup is useless.")
        if old := self.expired_backups(keep):
            print(f"Backups beyond the newest {keep}, to delete by hand together with their snapshots: {', '.join(old)}")
        return {"stamp": stamp, "created": created.isoformat(timespec="seconds"), "database": snapshots[0], "volume": snapshots[1],
                "manifest": hashlib.sha256((output / "backup.json").read_bytes()).hexdigest(), "quiesced": True, "versions": versions}

    # --- Teardown ----------------------------------------------------------------------------------------------------
    def instance(self, name):
        """Host by its name, or None. The terminated ones stay visible for a while."""
        found = self.aws("ec2", "describe-instances", "--filters", json.dumps(
            [{"Name": "tag:Name", "Values": [f"{self.names}-{name}"]},
             {"Name": "instance-state-name", "Values": ["pending", "running", "stopping", "stopped"]}]))["Reservations"]
        hosts = [host for row in found for host in row["Instances"]]
        if len(hosts) > 1:
            raise SystemExit(f"Expected one host {self.names}-{name} and found {len(hosts)}")
        return hosts[0] if hosts else None

    def database_exists(self):
        rows = self.aws("rds", "describe-db-instances")["DBInstances"]
        return any(row.get("DBInstanceIdentifier") == self.database for row in rows)

    def quiesce(self):
        """Stop every writer, so the databases, Kafka and the photos agree with each other."""
        self.running_tasks()
        services = [(cluster, service) for cluster in (f"{self.names}-identity-fargate", f"{self.names}-reports")
                    for service in (self.aws("ecs", "list-services", "--cluster", cluster, check=False) or {}).get("serviceArns", [])]
        # The Scraper goes first: no collection may start while the others stop. A request that stays in its database expires.
        for cluster, service in sorted(services, key=lambda row: not row[1].endswith("-scraper")):
            self.aws("ecs", "update-service", "--cluster", cluster, "--service", service, "--desired-count", "0")
        deadline = time.monotonic() + 10 * 60
        while running := self.running_tasks():
            if time.monotonic() > deadline:
                raise SystemExit(f"{running} service tasks are still running, so nothing was backed up or destroyed")
            time.sleep(10)
        host = self.instance("data")
        if host and host["State"]["Name"] != "stopped":
            self.aws("ec2", "stop-instances", "--instance-ids", host["InstanceId"])
            self.aws("ec2", "wait", "instance-stopped", "--instance-ids", host["InstanceId"], raw=True)
        print("Services and data host stopped", flush=True)

    def start_database(self):
        if self.database_exists() and self.status_of_database() in ("stopping", "stopped"):
            self.wait_for_database("stopped")
            self.aws("rds", "start-db-instance", "--db-instance-identifier", self.database)
            print("Starting RDS", flush=True)
            self.wait_for_database("available")
        self.save(database_started=False)

    def wake(self):
        """Academy starts the hosts of a new session, but not a stopped database or a host stopped by "down" or "contain"."""
        self.start_database()
        for name in HOSTS:
            host = self.instance(name)
            if host and host["State"]["Name"] in ("stopping", "stopped"):
                self.aws("ec2", "wait", "instance-stopped", "--instance-ids", host["InstanceId"], raw=True)
                self.aws("ec2", "start-instances", "--instance-ids", host["InstanceId"])

    def balancers(self):
        return [row for row in self.aws("elbv2", "describe-load-balancers")["LoadBalancers"]
                if row["LoadBalancerName"].startswith(f"{self.names}-")]

    def still_active(self, balancers):
        """{name: (state that AWS reports, request that stops it or None if it is already stopping)}. Empty when all is stopped."""
        found = {}
        # A cluster that does not exist is an answer. Any error stops here, so it never looks like "no services".
        clusters = self.aws("ecs", "describe-clusters", "--clusters", f"{self.names}-identity-fargate", f"{self.names}-reports")["clusters"]
        for cluster in (row["clusterName"] for row in clusters if row["status"] == "ACTIVE"):
            names = self.aws("ecs", "list-services", "--cluster", cluster)["serviceArns"]
            for row in self.aws("ecs", "describe-services", "--cluster", cluster, "--services", *names)["services"] if names else ():
                running = row["runningCount"] + row["pendingCount"]
                if row["desiredCount"] or running:
                    found[f"service {row['serviceName']}"] = f"{row['desiredCount']} wanted, {running} running", (
                        "ecs", "update-service", "--cluster", cluster, "--service", row["serviceName"], "--desired-count", "0"
                    ) if row["desiredCount"] else None
        for name in HOSTS:
            host = self.instance(name)
            if host and (state := host["State"]["Name"]) != "stopped":
                found[f"host {name}"] = state, None if state == "stopping" else (
                    "ec2", "stop-instances", "--instance-ids", host["InstanceId"])
        if self.database_exists() and (state := self.status_of_database()) != "stopped":
            # In any other state AWS refuses the request, so it waits until the database is available.
            found["RDS"] = state, ("rds", "stop-db-instance", "--db-instance-identifier", self.database) if state == "available" else None
        for row in self.balancers() if balancers else ():
            found[f"load balancer {row['LoadBalancerName']}"] = "exists", (
                "elbv2", "delete-load-balancer", "--load-balancer-arn", row["LoadBalancerArn"])
        return dict(sorted(found.items(), key=lambda row: not row[0].endswith("-scraper")))  # The same order as in quiesce.

    def contain(self, balancers=False, minutes=20):
        """Stop what costs money without deleting data. The requests take seconds; then it asks AWS until everything is really stopped,
        and repeats the requests that did not work. True only if AWS confirms all of it. Deleting the load balancers is explicit."""
        self.save(contained={"requested": now().isoformat(timespec="seconds"), "confirmed": None},
                  **({"lifecycle": "stopping"} if self.state.get("lifecycle") == "up" else {}))
        rows = self.balancers()
        if rows and balancers:
            self.confirm(f"Delete the load balancers {', '.join(row['LoadBalancerName'] for row in rows)}?")
        record, deadline, seen = self.local_session(), now() + datetime.timedelta(minutes=minutes), {}
        if record and moment(record["ends"]) > now():
            deadline = min(deadline, moment(record["ends"]))
        try:
            while active := self.still_active(balancers):
                for name, (state, request) in active.items():
                    if seen.get(name) != state:
                        print(f"  {name}: {state}", flush=True)
                    if request:
                        self.aws(*request, check=False, raw=True)
                for name in set(seen) - set(active):
                    print(f"  {name}: stopped", flush=True)
                seen = {name: state for name, (state, _) in active.items()}
                if now() >= deadline:
                    break
                time.sleep(15)
        except SystemExit as error:
            pending = ", ".join(f"{name} ({state})" for name, state in seen.items()) or "nothing was checked"
            self.decide("contain", False, f"AWS stopped answering, so these are NOT confirmed: {pending}")
            raise error
        if active:
            self.decide("contain", False, "AWS still reports " + ", ".join(f"{name} ({state})" for name, (state, _) in active.items()))
            print("Repeat \"contain\" while the session continues, or check them in the AWS console.")
        else:
            self.save(contained={**self.state["contained"], "confirmed": now().isoformat(timespec="seconds")})
            self.decide("contain", True, "AWS confirms that services, hosts and RDS are stopped"
                        + (" and the load balancers are deleted" if balancers else ""))
        if rows and not balancers:
            print(f"  {len(rows)} load balancers still cost money. \"contain --delete-load-balancers\" deletes them")
        print("Contained is not destroyed. Disks, snapshots and addresses still cost money, AWS starts RDS again after 7 days, and the "
              "next lab session starts the hosts. Use \"down\" at the beginning of that session.")
        return not active

    def verify_downloaded(self, stamp, files, versions):
        """The same versions and the SHA-256 of every file, from one download. One request for each file took almost five minutes of "up"."""
        def current():
            rows = self.aws("s3api", "list-object-versions", "--bucket", self.backups, "--prefix", f"{stamp}/").get("Versions") or []
            # Without versioning this list says "null", and HEAD, which recorded the versions, says nothing.
            return {row["Key"].removeprefix(f"{stamp}/"): (None if row["VersionId"] == "null" else row["VersionId"], row["ETag"])
                    for row in rows if row["IsLatest"]}

        before = current()
        if changed := sorted(name for name, version in (versions or {}).items() if name not in before or before[name][0] != version):
            raise SystemExit(f"Backup object version changed: {changed[0]}")
        with tempfile.TemporaryDirectory() as folder:
            self.aws("s3", "cp", f"s3://{self.backups}/{stamp}", folder, "--recursive", "--only-show-errors", raw=True)
            for name, digest in files.items():
                path = Path(folder) / name
                if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                    raise SystemExit(f"Backup object checksum mismatch: {name}")
        if current() != before:
            raise SystemExit("The backup changed during its verification")

    def verify_recovery(self, download=False):
        """The backup that will rebuild the environment, checked in AWS right before it is needed."""
        recovery = self.state["recovery"]
        one = self.aws("rds", "describe-db-snapshots", "--db-snapshot-identifier", recovery["database"])["DBSnapshots"][0]
        two = self.aws("ec2", "describe-snapshots", "--snapshot-ids", recovery["volume"])["Snapshots"][0]
        if (one["Status"], two["State"]) != ("available", "completed") or not (one["Encrypted"] and two["Encrypted"]):
            raise SystemExit("The snapshots of the last backup are not usable")
        stamp, versions = recovery["stamp"], recovery.get("versions")
        manifest = self.verify_backup_object(stamp, "backup.json", recovery["manifest"], versions, read=True)
        files = json.loads(manifest)["files"]
        if versions is not None and set(versions) != {*files, "backup.json"}:
            raise SystemExit("The recorded backup versions do not match the manifest")

        def verify(name):
            self.verify_backup_object(stamp, name, files[name], versions)
            return name

        if download:
            self.verify_downloaded(stamp, files, versions)
        elif list(each(verify, files)) != list(files):
            raise SystemExit("Not every file of the backup was verified")
        print(f"Backup {stamp} verified: two encrypted snapshots and {len(files) + 1} files", flush=True)

    def compare_recovery(self):
        """Every table of the restored instance against the backup, before any service can write."""
        recovery = self.state["recovery"]
        with tempfile.TemporaryDirectory() as folder:
            for name in ("backup.json", "inventory.json.gpg"):
                (Path(folder) / name).write_bytes(
                    self.aws("s3", "cp", f"s3://{self.backups}/{recovery['stamp']}/{name}", "-", "--only-show-errors", raw=True))
            manifest = json.loads((Path(folder) / "backup.json").read_bytes())
            if hashlib.sha256((Path(folder) / "inventory.json.gpg").read_bytes()).hexdigest() != manifest["files"]["inventory.json.gpg"]:
                raise SystemExit("The inventory of the backup is damaged")
            expected = Vault(folder).inventory()
        try:
            self.transfer_storage(True)
            # The snapshot has the databases that existed then, not the ones that this run will add.
            found = self.read_databases(tuple(expected), dump=False)[1]
        finally:
            self.transfer_storage(False)
        if wrong := differences(expected, found):
            raise SystemExit("The restored data does not match the backup: " + ", ".join(wrong[:10]))
        print(f"Restored data verified: {sum(map(len, expected.values()))} tables, "
              f"{sum(count for tables in expected.values() for count, _ in tables.values())} rows, 0 mismatches")

    def reusable_backup(self):
        """An interrupted teardown or reconstruction can keep its backup only if nothing could write after it."""
        recovery, lifecycle = self.state.get("recovery"), self.state.get("lifecycle")
        if not recovery:
            return False
        # The destruction already began, or a reconstruction stopped before anything that writes existed. The stage matters: "up" after
        # an abandoned teardown is also "starting", but its services can already have written.
        if self.state.get("destroying") or (lifecycle == "starting" and self.state.get("stage") == STAGES[0]):
            return True
        if recovery.get("verified"):
            return False
        host = self.instance("data")
        return bool(lifecycle == "stopping" and not self.running_tasks() and host and host["State"]["Name"] == "stopped"
                    and moment(host["LaunchTime"]) < moment(recovery["created"]))

    def destroy_plan(self):
        """Addresses that would be deleted. It stops if the plan contains anything that is not disposable."""
        document = self.plan_document(self.variables(self.state["stage"]), "-destroy")
        return script("disposable").check_destroy(document or {}, self.account, self.environment, {
            **self.state["persistent"], "certificate": self.state.get("certificate_arn"), "photos": self.photos,
            "backups": self.backups, "state": self.state_bucket})

    def release_database(self):
        """Switch off the deletion protection. Terraform must change only that, and only here."""
        if not self.database_exists():
            return
        # "contain" stops it, and a stopped instance cannot be changed.
        self.start_database()
        values = self.variables(self.state["stage"])
        values["postgres_rds"]["deletion_protection"] = False
        self.wait_for_database("available")
        document = self.plan_document(values, f"-target={DATABASE_ADDRESS}")
        script("disposable").check_database_release(document or {}, DATABASE_ADDRESS)
        if document:
            self.apply_plan()

    def preserve_evidence(self, output, addresses):
        """Encrypted copy of what a teardown erases and "up" cannot rebuild: logs, deployment events and running revisions."""
        stamp = now().strftime("%Y%m%dT%H%M%SZ")
        folder = outside_repository(Path(output) / f"evidence-{stamp}")
        vault = Vault(folder)
        vault.write("destroy-plan.json", json.dumps(addresses, indent=2).encode())
        if (self.work / "guards.log").is_file():
            vault.write("guards.log", (self.work / "guards.log").read_bytes())
        for cluster in (f"{self.names}-identity-fargate", f"{self.names}-reports"):
            # A cluster that an earlier attempt already destroyed has no services. Its evidence was saved by that attempt.
            names = (self.aws("ecs", "list-services", "--cluster", cluster, check=False) or {}).get("serviceArns", [])
            if names:
                services = self.aws("ecs", "describe-services", "--cluster", cluster, "--services", *names)["services"]
                tasks = [self.aws("ecs", "describe-task-definition", "--task-definition", row["taskDefinition"])["taskDefinition"]
                         for row in services]
                vault.write(f"ecs/{cluster}.json", json.dumps({"services": services, "taskDefinitions": tasks}).encode())
        # The state names every log group that this teardown erases, so a new one cannot be forgotten.
        state = self.terraform("state", "pull").stdout
        vault.write("platform.tfstate", state)
        groups = [item["attributes"]["name"] for row in json.loads(state or b"{}").get("resources", [])
                  if row["type"] == "aws_cloudwatch_log_group" and row["mode"] == "managed" for item in row["instances"]]
        saved = {}
        for group in groups:
            found = self.aws("logs", "describe-log-groups", "--log-group-name-prefix", group)["logGroups"]
            if any(row["logGroupName"] == group for row in found):
                events = self.aws("logs", "filter-log-events", "--log-group-name", group)["events"]
                vault.write(f"logs/{group.strip('/').replace('/', '__')}.json", json.dumps(events).encode())
                saved[group] = len(events)
        vault.seal({"environment": self.environment, "created": stamp, "backup": self.state["recovery"]["stamp"],
                    "release": self.state.get("release"), "log_events": saved}, "evidence.json")
        self.upload_backup(folder, f"evidence/{stamp}", "evidence.json")
        print(f"Evidence saved in {folder}: {sum(saved.values())} log events of {len(saved)} groups", flush=True)

    def leftovers(self):
        """Resources of this environment that cost money and should not exist after a teardown."""
        rows = [row["LoadBalancerName"] for row in self.balancers()]
        rows += [name for name in HOSTS if self.instance(name)]
        return rows + ([self.database] if self.database_exists() else [])

    def persistent_present(self):
        persistent = self.state["persistent"]
        self.aws("ec2", "describe-vpcs", "--vpc-ids", persistent["vpc_id"])
        self.aws("ec2", "describe-subnets", "--subnet-ids", *persistent["public_subnet_ids"], *persistent["private_subnet_ids"])
        self.aws("ec2", "describe-volumes", "--volume-ids", persistent["data_volume_id"])
        self.aws("ecr", "describe-repositories", "--repository-names", *(
            f"{self.project}/{name}" for name in persistent["ecr_repository_urls"]))
        self.aws("acm", "describe-certificate", "--certificate-arn", self.state["certificate_arn"])
        for bucket in (self.photos, self.backups, self.state_bucket):
            self.aws("s3api", "head-bucket", "--bucket", bucket, "--expected-bucket-owner", self.account, raw=True)
        print("Persistent resources verified: network, data volume, registry, certificate and buckets")

    def separated(self):
        if not self.state.get("persistent"):
            raise SystemExit("The persistent resources still share their Terraform state with the rest. Use the split command first")
        if not self.fenced():
            raise SystemExit("The old state path is open, so an older workflow could create a second environment. \"up\" closes it")

    def down(self, output):
        """Verified backup, and then the destruction of everything that can be rebuilt. It can be repeated."""
        target = script("deployment_target").load(self.environment)["account_id"]
        if not self.disposable or self.account != target:
            raise SystemExit(f"Only the {self.environment.upper()} account of targets.json can be destroyed ({target})")
        self.separated()
        if self.state.get("lifecycle") == "down":
            print(f"The environment is already down. Its last verified backup is {self.state['recovery']['stamp']}")
            return
        if self.reusable_backup():
            print(f"Continuing with the backup {self.state['recovery']['stamp']}")
            # The next reconstruction must compare it again.
            self.save(recovery={**self.state["recovery"], "verified": False}, source="snapshot")
            # A new Academy session starts the hosts again.
            if self.instance("data"):
                self.quiesce()
        else:
            if not self.enough("verified backup", self.estimate("stop", "backup")):
                self.give_up("There is no time for a verified backup, so nothing was destroyed.")
            if not self.enough("complete teardown", self.teardown_minutes()):
                print("The backup starts now. The destruction only starts if there is still time after it.", flush=True)
            # A refused plan must not cost a backup or stop any service.
            self.destroy_plan()
            self.attempt("down")
            self.save(lifecycle="stopping")
            with self.step("stop"):
                self.quiesce()
            try:
                with self.step("backup"):
                    folder = Path(output) / now().strftime("%Y%m%dT%H%M%SZ")
                    recovery = self.backup(folder, start=True, park=False)
                    if not recovery.pop("quiesced"):
                        raise SystemExit("A service started during the backup, so nothing was destroyed. Repeat the command")
                    rehearse(Vault(folder))
                    # Recorded only when it is usable, so a damaged copy is never taken again by the next attempt.
                    self.state["recovery"] = {**recovery, "verified": False}
                    self.verify_recovery()
                    self.save(source="snapshot")
            except SystemExit as error:
                self.decide("destruction", False, f"the backup was not verified: {str(error).splitlines()[0]}")
                raise
        with self.step("destroy"):
            addresses = self.destroy_plan()
            if addresses:
                self.preserve_evidence(output, addresses)
            print(f"{len(addresses)} resources of the {self.environment} account {self.account} will be destroyed; none is persistent", flush=True)
            self.confirm("Destroy them?")
            self.require_stopped_tasks()
            self.verify_recovery()
            # After the confirmation, which can take long.
            if not self.enough("destruction", self.estimate("destroy")):
                self.give_up("The backup is verified, but there is no time to destroy everything.")
            self.save(lifecycle="stopping", destroying=True)
            self.release_database()
            for attempt in range(1, 5):
                # Some network interfaces take minutes to disappear. Every attempt is planned and checked again.
                if not self.destroy_plan():
                    break
                self.require_stopped_tasks()
                self.verify_recovery()
                if attempt > 1 and not self.enough("another attempt", 5):
                    self.give_up("The destruction is not finished.")
                if attempt == 4 or (self.apply_plan(check=False).returncode and attempt == 3):
                    raise SystemExit("Some resources could not be destroyed. Repeat the command: it continues from here")
        if rows := self.leftovers():
            raise SystemExit("Terraform finished, but these resources still exist and cost money: " + ", ".join(rows))
        self.persistent_present()
        self.save(lifecycle="down", stage=STAGES[0], destroying=False, database_started=False, contained=None)
        self.timing("down")
        print("The environment is down. \"up\" rebuilds it from this backup.")

    def give_up(self, reason):
        """Not enough time: what can be stopped in seconds is stopped, and the next session continues."""
        print("Stopping what costs money instead", flush=True)
        if not self.contain():
            reason += " Some resources are NOT confirmed as stopped: see the list above."
        raise SystemExit(f"{reason} Repeat \"down\" at the beginning of the next session. If minutes remain, "
                         "\"contain --delete-load-balancers\" also deletes the load balancers.")

    # --- Separation of the states ------------------------------------------------------------------------------------
    def split(self, apply):
        """Move the persistent resources to their own state. AWS resources do not change."""
        if self.state.get("persistent"):
            print("The states are already separated")
            return
        self.splitting = True
        rules, old = script("disposable"), platform_key(self.environment, False)
        copy = f"clean-platform/{self.environment}.before-split.tfstate"
        if self.stored(old + ".tflock"):
            raise SystemExit("Another Terraform command holds the lock of the old state. Wait for it, or review it by hand")
        current = self.stored(old)
        # After an interruption the old path can already be closed. Its content is in the copy.
        closed = bool(current) and json.loads(current) == FENCE
        original = self.stored(copy) if closed else current
        if not original:
            raise SystemExit("There is no state to separate")

        def pulled(layer):
            self.init(layer)
            content = self.terraform("state", "pull", layer=layer).stdout
            return content if rules.content(json.loads(content or b"{}")) else None

        stored = {layer: pulled(layer) for layer in ("persistent", "platform")}

        def local(*args):
            execute(["terraform", f"-chdir={folder}", *args], env={"TF_DATA_DIR": str(Path(folder) / "data")})

        with tempfile.TemporaryDirectory() as folder:
            platform, persistent, moved = rules.split_state(original, folder, local)
        if not moved:
            raise SystemExit("The state has no persistent resources to move")
        wanted = {"persistent": persistent, "platform": platform}
        for layer, content in stored.items():
            if content and rules.content(json.loads(content)) != rules.content(json.loads(wanted[layer])):
                raise SystemExit(f"The {layer} state already holds other resources. Review it by hand")
        print(f"{len(rules.content(json.loads(persistent)))} persistent resources, {len(rules.content(json.loads(platform)))} disposable")
        self.rehearse_split(platform, stored["persistent"] or persistent)
        if not apply:
            print("Nothing was changed. Repeat the command with --apply to separate the states")
            return
        if enabled := rules.not_frozen(self.gh, self.repository()):
            raise SystemExit("The deployments of QA are not frozen, so nothing was changed. These workflows still have code from before "
                             f"the separation: {', '.join(enabled)}. Use scripts/qa-deployment-freeze.py on")
        # One could have started before the freeze.
        self.no_deployments("split")
        self.confirm("Separate the states? No AWS resource changes.")
        # First the copy, then the old path is closed, and then the new states. After any interruption the copy has every resource.
        if not closed:
            self.aws("s3", "cp", "-", f"s3://{self.state_bucket}/{copy}", "--sse", "AES256", "--only-show-errors", data=original, raw=True)
            if self.stored(copy) != original:
                raise SystemExit("The copy of the original state could not be verified, so nothing was changed")
            self.fence()
        for layer, content in wanted.items():
            if not stored[layer]:
                self.push_state(layer, content)
        self.apply_persistent()
        self.save(certificate_arn=self.outputs("persistent")["certificate_arn"], lifecycle="starting")
        print("The states are separated. The workflows stay blocked until \"up\" finishes")

    def push_state(self, layer, content):
        file = self.work / "push.tfstate"
        try:
            file.write_bytes(content)
            self.terraform("state", "push", str(file), layer=layer)
        finally:
            file.unlink(missing_ok=True)
        rules = script("disposable")
        if rules.content(json.loads(self.terraform("state", "pull", layer=layer).stdout)) != rules.content(json.loads(content)):
            raise SystemExit(f"The {layer} state was not stored correctly")

    def rehearse_split(self, platform, persistent):
        """Plan both stacks against copies of the new states. The plans are never applied."""
        rules, copies = script("disposable"), ".rehearsal"

        def clean():
            for layer in ("platform", "persistent"):
                self.aws("s3", "rm", f"s3://{self.state_bucket}/{self.state_key(layer, copies)}", "--only-show-errors", raw=True)

        clean()
        try:
            for layer, content in (("persistent", persistent), ("platform", platform)):
                self.init(layer, copies)
                self.push_state(layer, content)
            document = self.plan_document(
                persistent_variables(self.settings, self.environment, self.account, self.state), layer="persistent")
            changed = [f"{row['address']} ({'/'.join(row['change']['actions'])})" for row in rules.changes(document or {})
                       if row["type"] != "terraform_data" or row["change"]["actions"] != ["create"]]
            if changed:
                raise SystemExit("The persistent stack does not match the real resources: " + ", ".join(changed))
            # Without changes, an interrupted separation had already applied it.
            planned = document["planned_values"]["outputs"]["persistent"]["value"] if document else self.outputs("persistent")["persistent"]
            document = self.plan_document(variables(
                self.settings, self.environment, self.account, {**self.state, "persistent": planned}, self.state["stage"]))
            rows = rules.changes(document or {})
            wrong = [row["address"] for row in rows if row["type"] in rules.PERSISTENT or
                     (row["type"] in PROTECTED and "delete" in row["change"]["actions"])]
            if wrong:
                raise SystemExit("The separation would change resources that must stay: " + ", ".join(wrong))
            if blocked := [row for row in rows if row["address"] == DATABASE_ADDRESS and not rules.unprotects(row)]:
                # "down" would refuse it, but only after paying for a complete backup.
                raise SystemExit(f"RDS differs from Terraform, so the first teardown would refuse it: {', '.join(sorted(rules.differing(blocked[0])))}")
            print(f"Rehearsal: the persistent resources do not change. Pending changes of the disposable ones: {len(rows)}"
                  + "".join(f"\n  - {'/'.join(row['change']['actions'])} {row['address']}{rules.reason(row)}" for row in rows))
        finally:
            clean()
            for layer in ("platform", "persistent"):
                self.init(layer)

    # --- Services ----------------------------------------------------------------------------------------------------
    def check_dns(self, outputs, wait=True):
        """The certificate and the public name depend on an external DNS. Without waiting it only publishes the records."""
        host, balancer = self.state["host"], outputs["gateway_public_alb_dns_name"]

        def pending():
            status = self.aws("acm", "describe-certificate", "--certificate-arn", outputs["certificate_arn"])["Certificate"]["Status"]
            records = {} if status == "ISSUED" else {row["name"]: row["value"] for row in outputs["certificate_dns_records"]}
            if not resolve(host) & resolve(balancer):
                records[host] = balancer
            return status, records

        status, records = pending()
        if records and self.parameters([DNS_TOKEN]):
            changed = script("dynv6").publish(self.value(DNS_TOKEN), records)
            print(f"DNS records updated: {', '.join(changed) or 'none, they were already correct'}", flush=True)
            deadline = time.monotonic() + 15 * 60
            while wait and records and time.monotonic() < deadline:
                time.sleep(15)
                status, records = pending()
        if records and wait:
            raise Waiting("Publish these records in the external DNS, wait a few minutes and repeat the same command:\n  "
                          + "\n  ".join(f"CNAME  {name}  ->  {value}" for name, value in records.items())
                          + f"\nCertificate: {status}")

    def realm(self):
        wait_for(f"https://{self.state['host']}/auth/realms/huellamap/.well-known/openid-configuration", "Identity")
        config = self.outputs()["realm_task"]
        script("run-database-bootstrap").run_task(config, config["task_definition"], ("rds-ca", "reconcile"), 900)
        print("Realm ready")

    def e2e_role(self):
        """Gives ORGANIZATION to the dedicated E2E account. infrastructure/realm/grant-e2e-organization.py explains its limits."""
        target = script("deployment_target").load(self.environment)["account_id"]
        if self.environment != "qa" or self.account != target:
            raise SystemExit(f"This only exists for the QA account of targets.json ({target})")
        self.separated()
        if self.state.get("lifecycle") != "up":
            raise SystemExit("QA is not running. Finish \"up\" first")
        config = self.outputs()["realm_task"]
        text = (ROOT / "infrastructure/realm/grant-e2e-organization.py").read_text(encoding="utf-8")
        try:
            script("run-database-bootstrap").run_task(config, config["task_definition"], ("rds-ca", "reconcile"), 600,
                                                      [{"name": "reconcile", "command": [text]}])
        except BaseException:
            # The task may have stopped before it could delete the temporary administrator. The normal one always deletes it.
            print("The role was not confirmed. Running the normal realm task, which deletes the temporary administrator", flush=True)
            try:
                self.realm()
            except BaseException:
                self.alert("CLEANUP NOT CONFIRMED: the temporary Keycloak administrator may still exist. Repeat this command")
                raise
            print("The temporary administrator was deleted")
            raise
        print("The E2E account has the ORGANIZATION role, nothing else changed, and the temporary administrator was deleted")

    def migrate_reports(self):
        """Before the new version starts. For the first version, the service is still at zero."""
        os.environ["AWS_REGION"] = self.region
        tasks = script("run-reports-ecs-task")
        cluster = f"{self.project}-{self.environment}-reports"
        stopped = tasks.describe_service(cluster, "reports")["desiredCount"] == 0
        image = (f"{self.account}.dkr.ecr.{self.region}.amazonaws.com/{self.project}/reports-service@"
                 + self.state["images"]["reports-service"])
        arguments = argparse.Namespace(cluster=cluster, service="reports", mode="migrate", bootstrap=stopped, timeout=900)
        if tasks.migrate(arguments, None, image):
            raise SystemExit("The Reports migration failed, so the service was not changed")

    def verify(self):
        host = f"https://{self.state['host']}"
        self.check_images()
        for path, expected in {"/": 200, "/auth/realms/huellamap": 200, "/api/reports": 200, "/api/search/reports": 200,
                               "/api/analytics/reports/summary": 401,
                               **({"/api/map/density?west=-82&south=-6&east=-74&north=2&zoom=5": 200} if "map" in enabled(self.state) else {}),
                               **({"/api/organizations/mine": 401} if "organization" in enabled(self.state) else {})}.items():
            wait_for(host + path, path, expected)
        if self.plan("running"):
            raise SystemExit("The services answer, but a second plan still shows changes")
        print(f"{host} is ready. A second plan shows no changes.")

    def check_images(self):
        """The services must run exactly the approved digests."""
        for cluster, services in ((f"{self.names}-identity-fargate", {"identity": f"{self.names}-identity", "web": f"{self.names}-web"}),
                                  (f"{self.names}-reports", {"reports": "reports", "search": f"{self.names}-search",
                                                             "analytics": f"{self.names}-analytics", **{
                                      name: f"{self.names}-{name}" for name in enabled(self.state)}})):
            rows = self.aws("ecs", "describe-services", "--cluster", cluster, "--services", *services.values())["services"]
            for container, service in services.items():
                row = next(row for row in rows if row["serviceName"] == service)
                task = self.aws("ecs", "describe-task-definition", "--task-definition", row["taskDefinition"])["taskDefinition"]
                wanted = self.state["images"]["web" if container == "web" else f"{container}-service"]
                # Enrichment and Deduplication have several containers of the same image, besides the credentials one.
                same = [item["image"] for item in task["containerDefinitions"]
                        if item["name"] == container or (container in ("scraper", "enrichment", "deduplication") and item["name"] != "storage-credentials")]
                if not same or any(image.rsplit("@", 1)[-1] != wanted for image in same):
                    raise SystemExit(f"{service} uses {', '.join(sorted(set(same)))} instead of the approved {wanted}")
        print("The services use the approved image digests")

    def wait_for_host(self, minutes=25):
        """The certificates survive the data host, so this host says when it has finished."""
        host, deadline = self.outputs()["data_host"]["instance_id"], time.monotonic() + minutes * 60
        while not self.parameters([HOST_READY]) or self.value(HOST_READY).strip() != host:
            if time.monotonic() > deadline:
                raise SystemExit(f"The data host {host} did not finish. Read its log through Session Manager and repeat the command.")
            time.sleep(15)

    def database_host(self, value):
        """The data host starts n8n only with an address. "pending" withdraws the one of the last installation."""
        if not self.parameters([DATABASE_HOST]) or self.value(DATABASE_HOST).strip() != value:
            self.aws("ssm", "put-parameter", "--name", self.prefix + DATABASE_HOST, "--type", "SecureString", "--overwrite", "--value", value)

    def up(self, args):
        self.preflight("terraform", "docker")
        self.bucket(self.state_bucket, versions=True)
        with self.exclusive("up"):
            self.build(args)

    def build(self, args):
        state = self.load()
        if self.disposable and state.get("stage") and not state.get("persistent"):
            self.separated()
        if state.get("destroying"):
            raise SystemExit("A teardown is not finished. Repeat the down command first")
        installed = state.get("stage") == "running"
        if self.disposable:
            if not self.enough("up", self.estimate("update" if installed else "rebuild") + self.teardown_minutes()):
                raise SystemExit("There is not enough session time to finish \"up\" and to destroy it again. Nothing was started.")
            self.building = True
        rebuild = bool(state.get("recovery")) and not installed
        vault = None
        if args.restore and state.get("lifecycle") == "down":
            # Explicit alternative to the snapshot. The bootstrap still refuses to overwrite existing tables.
            self.save(restore="pending", source="dumps")
        if state.get("restore") == "pending" and not args.restore:
            raise SystemExit("This installation was started with --restore. Repeat the command with the same backup.")
        if args.restore and state.get("restore") != "done":
            if state and state.get("restore") is None:
                raise SystemExit("This installation started without a backup. A backup is only restored in a new installation.")
            vault = Vault(args.restore)
            vault.check()
        # Offline, so another release is refused before anything is created or billed.
        candidate = script("candidate-evidence").verify_archives(Path(args.release).resolve()) if args.release else None
        if vault and candidate and (manifest := vault.release()):
            same_release(candidate, manifest)
        host = args.host or state.get("host")
        if not host or not (args.release or state.get("images")):
            raise SystemExit("--host and --release are required the first time")
        if state.get("host", host) != host:
            raise SystemExit(f"This installation uses {state['host']}. Changing its public name is a separate task.")
        if not (args.academy_lab_role or state.get("academy_lab_role")):
            raise SystemExit("This installation uses LabRole and LabInstanceProfile, the only roles that AWS Academy offers. "
                             "They are broader than the services need. Accept it with --academy-lab-role.")
        for kind, name in (("role", "LabRole"), ("instance-profile", "LabInstanceProfile")):
            if self.aws("iam", f"get-{kind}", f"--{kind}-name", name, check=False) is None:
                raise SystemExit(f"{name} was not found. Check that this is an Academy account and that its lab is started.")
        # The databases of HM-68 that the backup has are also restored, with their services off.
        saved = {name: False for name, database in INTEGRATION.items()
                 if database and vault and self.environment == "qa" and f"db/{database}.dump" in vault.names("db")}
        # Kept for the whole life of the installation: a new image would replace the hosts.
        ami = state.get("ami_id") or self.aws("ssm", "get-parameter", "--name", AMI)["Parameter"]["Value"]
        self.save(environment=self.environment, account=self.account, host=host, ami_id=ami, academy_lab_role=True,
                  **({"integration": {**saved, **state.get("integration", {})}} if saved else {}),
                  **({"restore": "pending"} if vault else {}), **({"lifecycle": "starting"} if self.disposable and not installed else {}))

        self.secrets(vault)
        self.save(groq=bool(self.parameters([GROQ_KEY])))
        if services := enabled(state):
            needed = [name for service in services for name in INTEGRATION_SECRETS.get(service, ())]
            if missing := sorted(set(needed) - {name.removeprefix(self.prefix) for name in self.parameters(needed)} if needed else ()):
                raise SystemExit("Store these SecureString parameters first: " + ", ".join(self.prefix + name for name in missing))
            self.save(enrichment_groq=bool(self.parameters([ENRICHMENT_KEY])))
        self.bucket(self.photos)
        if self.disposable:
            if not self.fenced():
                self.fence()
            with self.step("persistent"):
                self.apply_persistent()
        self.init("platform")
        if state.get("transfer_storage") and not vault:
            # A previous restore or backup was interrupted.
            self.transfer_storage(False)
        if self.disposable:
            self.wake()
        if rebuild:
            self.attempt("up")
            # Before anything is billed: the backup and the approved images must exist.
            self.verify_recovery(download=True)
            self.use_sealed(candidate)
        if not installed:
            self.database_host("pending")
            with self.step("foundation"):
                self.apply("foundation")
            if self.disposable:
                # The load balancer exists. The name takes more than a minute to change, while the databases are compared.
                self.check_dns(self.outputs(), wait=False)
        if not self.use_sealed(candidate) and args.release:
            images, release = self.publish(args.release)
            self.save(images=images, release=release)
        if self.disposable:
            # From here the workflows wait until the end, also when only a new release is installed.
            self.save(lifecycle="starting")
        if not installed:
            with self.step("databases"):
                self.databases(vault)
                if created_databases := integration_databases(state):
                    self.save(extra_databases=sorted(created_databases))
                self.save(**({"restore": "done"} if vault else {}),
                          **({"recovery": {**state["recovery"], "verified": True}} if rebuild else {}))
            # The step checks the time before n8n can write.
            with self.step("DNS"):
                # The stage changes first: an interrupted reconstruction then needs a new backup.
                self.apply("data")
                self.database_host(self.outputs()["postgres_rds_address"])
                outputs = self.outputs()
                self.check_dns(outputs)
                self.save(certificate_arn=outputs["certificate_arn"])
            with self.step("identity"):
                self.apply("identity")
                self.realm()
            # Identity only needs RDS, so it starts while n8n and the messaging do. Every other service needs the data host.
            with self.step("data host"):
                self.wait_for_parameters((*DATA_PARAMETERS, *integration_parameters(state)), "The data host")
                self.wait_for_host()
            with self.step("services"):
                self.apply("services")
                # The parameters of the previous hosts survive a teardown, so only the ones of these hosts count.
                # A new lab session changes LaunchTime. The root disk keeps the moment when the host was created.
                created = min(disk["Ebs"]["AttachTime"] for disk in self.instance("storage-broker-primary")["BlockDeviceMappings"])
                self.wait_for_parameters(BROKER_PARAMETERS, "The storage broker", since=moment(created))
        else:
            self.database_host(self.outputs()["postgres_rds_address"])
        with self.step("start"):
            self.migrate_reports()
            self.apply("running")
            # A load balancer that was created again has another address.
            self.check_dns(self.outputs())
            self.realm()
            self.verify()
        if self.disposable:
            self.save(lifecycle="up", contained=None)
            self.steps["update" if installed else "rebuild"] = round((time.monotonic() - self.began) / 60, 1)
        self.timing("up")
        if self.disposable:
            print("The workflows use the account of targets.json and the output of the inputs command (docs/account-replacement.md).")
        if not any(state.get("events", {}).values()):
            print("Events are off, so Search and Analytics receive nothing yet (docs/account-replacement.md).")

    def integration(self, changes, overlap=None):
        """Which services of HM-68 the next "up" builds. Only while QA is down: the databases, the data host and the registries come
        before the services, and "up" already has that order. Turning one off keeps its database, its files and its registry."""
        if self.environment != "qa":
            raise SystemExit("The services of HM-68 only exist in QA")
        if self.state.get("lifecycle") != "down":
            raise SystemExit("Destroy QA with \"down\" first. The change is part of the next \"up\"")
        wanted = dict(self.state.get("integration", {}))
        for change in changes:
            name, _, value = change.partition("=")
            if name not in INTEGRATION or value not in ("on", "off"):
                raise SystemExit(f"Use --set <{'|'.join(INTEGRATION)}>=<on|off>")
            if value == "on" or name in wanted:
                wanted[name] = value == "on"
        if overlap is not None and not 0 <= overlap <= 720:
            raise SystemExit("--scraper-overlap goes from 0 to 720 minutes")
        needs = {"map_consumer": "map", "organization_batches": "organization"}
        events = {name: value and (name not in needs or bool(wanted.get(needs[name]))) and
                  (name != "external_reports" or any(wanted.values())) for name, value in self.state.get("events", {}).items()}
        self.save(integration=wanted, events=events, **({} if overlap is None else {"scraper_overlap": overlap}))
        print("Next \"up\": " + ", ".join(f"{name}={'on' if wanted.get(name) else 'off'}" for name in INTEGRATION))

    def events(self, changes):
        if self.state.get("stage") != "running" or self.state.get("lifecycle", "up") != "up":
            raise SystemExit("Finish the installation before activating events")
        wanted = dict(self.state.get("events", {}))
        for change in changes:
            name, _, value = change.partition("=")
            if name not in EVENTS or value not in ("on", "off"):
                raise SystemExit(f"Use --set <{'|'.join(EVENTS)}>=<on|off>")
            wanted[name] = value == "on"
        if (wanted.get("backfill") or wanted.get("n8n")) and not wanted.get("outbox"):
            raise SystemExit("The backfill and n8n need the outbox")
        self.use_sealed()
        self.state["events"] = wanted
        self.apply("running")
        print("Events: " + ", ".join(f"{name}={'on' if wanted.get(name) else 'off'}" for name in EVENTS))


def resolve(name):
    try:
        return {item[4][0] for item in socket.getaddrinfo(name, 443, socket.AF_INET)}
    except OSError:
        return set()


def wait_for(address, name, expected=200, minutes=10):
    deadline = time.monotonic() + minutes * 60
    while True:
        try:
            with urllib.request.urlopen(address, timeout=10) as response:
                status = response.status
        except urllib.error.HTTPError as error:
            status = error.code
        except OSError as error:
            status = type(error).__name__
        if status == expected:
            return
        if time.monotonic() > deadline:
            raise SystemExit(f"{name} answered {status} instead of {expected}. Read its CloudWatch log group and repeat the command.")
        time.sleep(10)


def rehearse(vault):
    """Restore every dump in a disposable container without network, and compare the rows and hashes."""
    expected = vault.inventory()
    if not expected:
        raise SystemExit("This backup has no inventory to compare with")
    image = re.search(r'"(docker\.io/postgis/postgis@sha256:[a-f0-9]{64})"', (STACK / "database.tf").read_text(encoding="utf-8"))[1]
    name = f"huellamap-rehearsal-{secrets.token_hex(4)}"

    def run(command, data=None, check=True):
        return execute(["docker", "exec", "-i", "-e", "PGUSER=postgres", "-e", f"DATABASES={' '.join(expected)}", "-e", "DUMP=0",
                        name, "bash", "-euo", "pipefail", "-c", command], data=data, check=check)

    began = time.monotonic()
    try:
        # The data stays in memory and disappears with the container.
        execute(["docker", "run", "-d", "--name", name, "--network", "none", "--tmpfs", "/var/lib/postgresql/data",
                 "--tmpfs", "/work", "-e", "POSTGRES_PASSWORD=local-only", image])
        for _ in range(60):
            # The final server is the only one that listens on TCP.
            if run("pg_isready -q -h 127.0.0.1", check=False).returncode == 0:
                break
            time.sleep(1)
        for database in expected:
            # RDS adds internal pg_attver options to its dumps.
            run(f"createdb -T template0 {database}; cat > /work/dump; pg_restore --no-owner --no-privileges -f - /work/dump | "
                f"sed -E '/^ALTER TABLE ONLY .* SET \\(pg_attver=[0-9]+\\);$/d' | "
                f"psql -Xq -v ON_ERROR_STOP=1 --single-transaction -d {database} >/dev/null", vault.read(f"db/{database}.dump"))
        run((JOBS / "backup.sh").read_text(encoding="utf-8").replace("\r\n", "\n"))
        found = unpack(run("cat /work/backup.tar").stdout)[1]
    finally:
        execute(["docker", "rm", "-f", name], check=False)
    if wrong := differences(expected, found):
        raise SystemExit("The restored data does not match the backup: " + ", ".join(wrong[:10]))
    for database, tables in expected.items():
        print(f"{database}: {len(tables)} tables, {sum(count for count, _ in tables.values())} rows, 0 mismatches")
    print(f"Restore rehearsed in {time.monotonic() - began:.0f} seconds")


def build_release(output):
    """Same steps as the QA Candidate workflow, for when its artifact is not available."""
    output = outside_repository(output)

    def git(*args):
        return execute(["git", "-C", str(ROOT), *args]).stdout.decode().strip()

    if git("status", "--porcelain"):
        raise SystemExit("Commit or discard the local changes first: a release comes from one commit")
    head = git("rev-parse", "HEAD")
    (output / "images").mkdir(parents=True)
    os.chdir(ROOT)
    execute([sys.executable, "scripts/candidate-images.py", str(output)], show=True, env={
        "GITHUB_SHA": head, "PROJECTION_RDS_CA_SHA256": json.loads(SETTINGS.read_text(encoding="utf-8"))["rds_ca_sha256"]})
    execute(["npm", "--prefix", "frontend", "ci"], show=True)
    execute(["npm", "--prefix", "frontend", "run", "build"], show=True)
    with tarfile.open(output / "frontend.tgz", "w:gz") as archive:
        archive.add(ROOT / "frontend/dist", ".")
    script("candidate-evidence").record(output, git("rev-parse", "HEAD^{tree}"), head, head)
    print(f"Release {head} ready in {output}. It was built on this computer, so it has no QA evidence.")


DISPOSABLE_COMMANDS = ("integration", "split", "down", "ready", "inputs", "unlock", "session", "contain", "e2e-role")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("release").add_argument("--output", required=True)
    command = commands.add_parser("verify")
    command.add_argument("--input", required=True)
    command.add_argument("--rehearse", action="store_true", help="Also restore it in a local container. Needs Docker.")
    for name in ("up", "status", "events", "backup", *DISPOSABLE_COMMANDS):
        command = commands.add_parser(name)
        command.add_argument("--environment", choices=("qa",) if name in DISPOSABLE_COMMANDS else ("qa", "prod"), required=True)
        command.add_argument("--account", required=True, help="Account that must own the active credentials.")
        command.add_argument("--yes", action="store_true", help="Apply the plans without asking.")
        if name == "up":
            command.add_argument("--host", help="Public name of the environment.")
            command.add_argument("--release", help="Folder with candidate.json, images/ and frontend.tgz.")
            command.add_argument("--restore", help="Folder of an encrypted backup. Only for a new installation.")
            command.add_argument("--academy-lab-role", action="store_true", help="Accept the shared roles of AWS Academy.")
        elif name == "events":
            command.add_argument("--set", action="append", required=True, metavar="NAME=on|off")
        elif name == "integration":
            command.add_argument("--set", action="append", default=[], metavar="SERVICE=on|off", help=", ".join(INTEGRATION))
            command.add_argument("--scraper-overlap", type=int, metavar="MINUTES",
                                 help="How far the Scraper reads again for posts that appear late. 15 by default.")
        elif name == "split":
            command.add_argument("--apply", action="store_true", help="Without it, only a rehearsal on copies of the states.")
        elif name == "down":
            command.add_argument("--output", required=True, help="Folder outside the repository. Each backup gets its own subfolder.")
        elif name == "ready":
            command.add_argument("--minutes", type=int, default=0, help="Time that the deployment needs, besides a teardown.")
        elif name == "contain":
            command.add_argument("--delete-load-balancers", action="store_true", help="They cost money even when nothing runs.")
        elif name == "session":
            when = command.add_mutually_exclusive_group()
            when.add_argument("--remaining", metavar="HH:MM", help="Remaining time that the lab page shows.")
            when.add_argument("--ends", metavar="TIME", help="End of the session, with its time zone.")
            command.add_argument("--reserve", type=int, choices=range(5, 61), default=10, metavar="N",
                                 help="Minutes at the end that no operation may use.")
            command.add_argument("--watch", action="store_true", help="Stay open and warn before the last moment to start down.")
        elif name == "backup":
            command.add_argument("--output", required=True)
            command.add_argument("--start-database", action="store_true", help="Start a stopped RDS and stop it at the end.")
            command.add_argument("--keep", type=int, choices=range(1, 31), default=3, metavar="N",
                                 help="Report the copies in S3 beyond the newest N.")
    args = parser.parse_args(argv)
    if args.command == "release":
        build_release(args.output)
        return 0
    if args.command == "verify":
        vault = Vault(args.input)
        print(f"{vault.verify()} encrypted files verified")
        if args.rehearse:
            rehearse(vault)
        return 0
    if not (len(args.account) == 12 and args.account.isdigit()):
        raise SystemExit("--account must be a 12 digit number")
    account = Account(args.environment, args.account, args.yes)
    if args.command == "up":
        try:
            account.up(args)
        except Waiting as step:
            print(step)
            return 3
        return 0
    if args.command == "session":
        if args.remaining or args.ends:
            account.record_session(args.remaining, args.ends, args.reserve)
        if args.watch:
            account.watch_session()
        elif warning := account.show_session():
            account.alert(warning[1])
        return 0
    account.preflight(*(() if args.command in ("status", "ready", "inputs", "unlock", "contain", "integration") else ("terraform", "docker")))
    if args.command == "unlock":
        holder = account.lock_holder()
        if holder:
            account.confirm(f"Remove the lock of \"{holder['operation']}\", started {holder['started']}?")
            account.aws("s3api", "delete-object", "--bucket", account.state_bucket, "--key", account.lock, raw=True)
        print("Lock removed" if holder else "There is no lock")
        return 0
    if not account.load():
        raise SystemExit("This account has no installation")
    if args.command == "status":
        print(json.dumps(account.state, indent=2, sort_keys=True))
    elif args.command == "ready":
        account.ready(args.minutes)
    elif args.command == "inputs":
        account.separated()
        print(json.dumps(wrapped_inputs(account.variables("running")), indent=2, sort_keys=True))
    else:
        with account.exclusive(args.command):
            # Another computer could have changed it while this one waited.
            account.load()
            if args.command == "contain":
                return 0 if account.contain(args.delete_load_balancers) else 1
            if args.command == "integration":
                account.integration(args.set, args.scraper_overlap)
                return 0
            if account.disposable and args.command != "down":
                # Of these, only the backup makes the next teardown safer, so it does not keep time for another one.
                needed = account.estimate(args.command) + (0 if args.command == "backup" else account.teardown_minutes())
                if not account.enough(args.command, needed):
                    raise SystemExit("There is not enough session time for this operation. Nothing was started.")
            if args.command == "split":
                account.split(args.apply)
                return 0
            account.init()
            if args.command == "events":
                account.events(args.set)
            elif args.command == "down":
                account.down(args.output)
            elif args.command == "e2e-role":
                account.e2e_role()
            else:
                account.backup(args.output, args.start_database, args.keep)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
