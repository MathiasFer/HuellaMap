#!/usr/bin/env python3
"""Build QA or PROD in an AWS account, and rebuild it in another one.

  release  --output DIR                     build the images and the web from this commit (or use a CI candidate)
  up       --environment qa --account ID --host NAME --release DIR --academy-lab-role [--restore DIR]
  status   --environment qa --account ID
  events   --environment qa --account ID --set outbox=on
  backup   --environment qa --account ID --output DIR [--start-database]
  verify   --input DIR [--rehearse]         check a backup without AWS, and restore it in a local container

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
STAGES = ("foundation", "data", "identity", "services", "running")
# Search and Analytics are projections: a new account rebuilds them from Reports. Their dumps are a safety copy.
DATABASES = ("keycloak", "reports", "n8n")
PROJECTIONS = ("search", "analytics")
SERVICES = ("identity-service", "reports-service", "search-service", "analytics-service")
EVENTS = ("search_consumer", "analytics_consumer", "outbox", "backfill", "n8n")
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
RELEASES = "app/releases"
JOBS = ROOT / "infrastructure/database-bootstrap"
AMI = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"


class Waiting(Exception):
    """A manual step outside AWS is pending."""


def script(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def execute(command, data=None, show=False, env=None, check=True):
    """Run a program. Its output is captured unless show is set, and errors never repeat the arguments."""
    program = shutil.which(command[0])
    if not program:
        raise SystemExit(f"{command[0]} is not installed")
    pipe = None if show else subprocess.PIPE
    result = subprocess.run([program, *command[1:]], input=data, stdout=pipe, stderr=pipe,
                            env={**os.environ, **(env or {})}, check=False)
    if check and result.returncode:
        lines = [] if show else (result.stderr or b"").decode(errors="replace").strip().splitlines()
        raise SystemExit(f"{' '.join(command[:3])} failed" + (f": {lines[-1][:300]}" if lines else ""))
    return result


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
    values = {
        "project_name": project, "environment": environment, "aws_region": region, "expected_account_id": account,
        "vpc_cidr": network["vpc_cidr"], "public_subnet_cidrs": network["public_subnet_cidrs"],
        "private_subnet_cidrs": network["private_subnet_cidrs"],
        "academy_lab_role": state["academy_lab_role"],
        "certificate_domains": [host],
        "photo_bucket_name": f"{project}-photos-{environment}-{account}",
        "postgres_rds": settings["postgres"],
        "database_bootstrap": {"execution_role_arn": role, "rds_ca_sha256": ca},
        # The script protects the temporary bucket itself, so a backup never applies Terraform.
        "database_restore_storage": False,
    }
    if reached >= STAGES.index("data"):
        values["data_host"] = {"private_ip": network["data_host_ip"], "ami_id": state["ami_id"],
                               "instance_profile_name": "LabInstanceProfile", "rds_ca_sha256": ca}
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
        if running:
            values["events"] = {name: bool(state.get("events", {}).get(name)) for name in EVENTS}
    return values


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

    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        self.passphrase = os.environ.get("HUELLAMAP_BACKUP_PASSPHRASE") or getpass.getpass("Backup passphrase: ")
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

    def seal(self, details):
        files = {path.relative_to(self.folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                 for path in sorted(self.folder.rglob("*.gpg"))}
        (self.folder / "backup.json").write_text(json.dumps({**details, "files": files}, indent=2) + "\n", encoding="utf-8")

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
        self.state = {}
        # One folder per account, so Terraform never mixes the settings of two accounts.
        self.work = ROOT / ".bootstrap" / f"{environment}-{account}"

    # --- AWS ---------------------------------------------------------------------------------------------------------
    def aws(self, *args, data=None, raw=False, check=True):
        result = execute(["aws", "--region", self.region, "--output", "json", *args], data=data, check=check)
        if result.returncode:
            return None
        return result.stdout if raw else json.loads(result.stdout or b"{}")

    def preflight(self):
        for program in ("aws", "terraform", "docker"):
            if not shutil.which(program):
                raise SystemExit(f"{program} is not installed")
        identity = self.aws("sts", "get-caller-identity", check=False)
        if identity is None:
            raise SystemExit(f"The AWS credentials are missing or expired. Refresh the ones of account {self.account} and "
                             "repeat the same command. Nothing was lost.")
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

    def load(self):
        """No progress file means a new installation. Any other error must not look like one."""
        key = f"bootstrap/{self.environment}.json"
        rows = self.aws("s3api", "list-objects-v2", "--bucket", self.state_bucket, "--prefix", key).get("Contents", [])
        self.state = json.loads(self.aws("s3", "cp", f"s3://{self.state_bucket}/{key}", "-", "--only-show-errors", raw=True)) \
            if any(row["Key"] == key for row in rows) else {}
        return self.state

    def save(self, **changes):
        self.state.update(changes)
        self.aws("s3", "cp", "-", f"s3://{self.state_bucket}/bootstrap/{self.environment}.json", "--sse", "AES256",
                 "--only-show-errors", data=json.dumps(self.state, indent=2, sort_keys=True).encode(), raw=True)

    def parameters(self, names):
        """Names that exist. The values are not requested."""
        found = self.aws("ssm", "describe-parameters", "--parameter-filters", json.dumps(
            [{"Key": "Name", "Option": "Equals", "Values": [self.prefix + name for name in names]}]))["Parameters"]
        return {row["Name"].removeprefix(self.prefix) for row in found}

    def wait_for_parameters(self, names, source, minutes=25):
        deadline = time.monotonic() + minutes * 60
        while missing := set(names) - self.parameters(names):
            if time.monotonic() > deadline:
                raise SystemExit(f"{source} did not publish {', '.join(sorted(missing))}. Read its log through Session "
                                 "Manager and repeat the command.")
            time.sleep(15)

    # --- Terraform ---------------------------------------------------------------------------------------------------
    def terraform(self, *args, show=False, check=True):
        return execute(["terraform", f"-chdir={STACK}", *args], show=show, check=check,
                       env={"TF_DATA_DIR": str(self.work / "terraform"), "TF_IN_AUTOMATION": "1"})

    def init(self):
        self.work.mkdir(parents=True, exist_ok=True)
        backend = self.work / "backend.hcl"
        backend.write_text("".join(f"{name} = {json.dumps(value)}\n" for name, value in {
            "bucket": self.state_bucket, "key": f"clean-platform/{self.environment}.tfstate", "region": self.region,
            "encrypt": True, "use_lockfile": True, "allowed_account_ids": [self.account]}.items()), encoding="utf-8")
        self.terraform("init", "-input=false", "-reconfigure", f"-backend-config={backend}")

    def plan(self, stage):
        values = self.work / "variables.tfvars.json"
        values.write_text(json.dumps(
            variables(self.settings, self.environment, self.account, self.state, stage), indent=2), encoding="utf-8")
        result = self.terraform("plan", "-input=false", "-no-color", "-lock-timeout=120s", "-detailed-exitcode",
                                f"-var-file={values}", f"-out={self.work / 'plan'}", check=False)
        if result.returncode not in (0, 2):
            raise SystemExit("Terraform plan failed:\n" + result.stderr.decode(errors="replace")[-3000:])
        if result.returncode == 0:
            return []
        document = json.loads(self.terraform("show", "-json", str(self.work / "plan")).stdout)
        # A plan can also change only its outputs; that must be applied too.
        return [change for change in document.get("resource_changes", [])
                if change["change"]["actions"] not in (["no-op"], ["read"])] or [{"address": "outputs", "type": "", "change": {"actions": ["update"]}}]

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
        refused = [change["address"] for change in removed if change["type"] in PROTECTED]
        if refused:
            raise SystemExit("The plan would delete or replace protected resources, so it was not applied: " + ", ".join(refused))
        print(f"{stage}: {len(changes)} changes in the {self.environment} account {self.account}; {len(removed)} removed or replaced"
              + "".join(f"\n  - {change['address']}" for change in removed), flush=True)
        if not self.yes and input("Apply them? [y/N] ").strip().lower() != "y":
            raise SystemExit("Nothing was applied. Repeat the command to continue.")
        self.terraform("apply", "-input=false", "-no-color", "-lock-timeout=120s", str(self.work / "plan"), show=True)

    def outputs(self):
        return {name: item["value"] for name, item in json.loads(self.terraform("output", "-json").stdout).items()}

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
                or sorted(row.get("name", "") for row in entries) != sorted((*SERVICES, "web"))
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
        if set(candidate["images"]) != set(SERVICES) or not candidate["frontend"]:
            raise SystemExit("The release must contain the four services and the web")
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
                for service, entry in candidate["images"].items()}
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
            script("run-database-bootstrap").clean(self.region, self.transfer)
            self.aws("s3api", "delete-bucket", "--bucket", self.transfer, raw=True)
            self.save(transfer_storage=False)
            print("Temporary storage deleted")

    def read_databases(self, names, dump=True):
        """Run the backup task with the current scripts. It returns the dumps and the inventory of each database."""
        config, launcher = self.outputs()["database_bootstrap"], script("run-database-bootstrap")
        key = f"backup/{secrets.token_hex(16)}.tar"
        credentials = json.loads(execute(["aws", "configure", "export-credentials", "--format", "process"]).stdout)

        def text(name):
            return (JOBS / name).read_text(encoding="utf-8").replace("\r\n", "\n")

        overrides = [
            {"name": "dump", "command": [text("backup.sh")], "environment": [
                {"name": "DATABASES", "value": " ".join(names)}, {"name": "DUMP", "value": str(int(dump))}]},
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
                for name in DATABASES:
                    path = Path(folder) / f"{name}.dump"
                    private_file(path, vault.read(f"db/{name}.dump"))
                    arguments += ["--restore", f"{name}={path}"]
                launcher.main(arguments)
            expected = {name: tables for name, tables in (vault.inventory() or {}).items() if name in DATABASES}
            if expected:
                wrong = differences(expected, self.read_databases(DATABASES, dump=False)[1])
                if wrong:
                    raise SystemExit("The restored data does not match the backup: " + ", ".join(wrong[:10]))
                print(f"Restored data verified: {sum(map(len, expected.values()))} tables, 0 mismatches")
            else:
                print("This backup has no inventory, so the restored rows were not compared")
        finally:
            self.transfer_storage(False)
        photos = [name for name in vault.names("s3-reports") if not name.endswith(".metadata.json")]
        for name in photos:
            key = name.removeprefix("s3-reports/").replace("__", "/")
            kind = json.loads(vault.read(f"{name}.metadata.json"))["ContentType"]
            self.aws("s3", "cp", "-", f"s3://{self.photos}/{key}", "--content-type", kind, "--only-show-errors",
                     data=vault.read(name), raw=True)
        print(f"Photos restored: {len(photos)}")

    def status_of_database(self):
        return self.aws("rds", "describe-db-instances", "--db-instance-identifier", self.database)["DBInstances"][0]["DBInstanceStatus"]

    def wait_for_database(self, wanted, minutes=30):
        deadline = time.monotonic() + minutes * 60
        while (status := self.status_of_database()) != wanted:
            if time.monotonic() > deadline:
                raise SystemExit(f"RDS is {status} instead of {wanted}. Check it before closing the session: it is billed while it runs")
            time.sleep(20)

    @contextlib.contextmanager
    def running_database(self, start):
        """A parked database runs only during the backup. The progress file remembers it if this computer stops."""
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
        finally:
            if self.state.get("database_started"):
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
        """Services that could still write while the backup is made."""
        rows = []
        for cluster in (f"{self.project}-{self.environment}-identity-fargate", f"{self.project}-{self.environment}-reports"):
            tasks = self.aws("ecs", "list-tasks", "--cluster", cluster, "--desired-status", "RUNNING", check=False)
            rows += tasks["taskArns"] if tasks else []
        return len(rows)

    def upload_backup(self, folder, stamp):
        """Durable copy that survives the teardown. backup.json goes last, so a copy without it is not complete."""
        self.bucket(self.backups)
        self.protect(self.backups, "AES256")
        target = f"s3://{self.backups}/{stamp}"
        # S3 checks the SHA-256 of every file before it accepts it.
        options = ("--sse", "AES256", "--checksum-algorithm", "SHA256", "--only-show-errors")
        self.aws("s3", "cp", str(folder), target, "--recursive", "--exclude", "backup.json", *options, raw=True)
        found = {row["Key"].removeprefix(f"{stamp}/"): row["Size"] for row in self.aws(
            "s3api", "list-objects-v2", "--bucket", self.backups, "--prefix", f"{stamp}/").get("Contents", [])}
        local = {path.relative_to(folder).as_posix(): path.stat().st_size for path in folder.rglob("*.gpg")}
        if found != local:
            raise SystemExit("The copy in S3 is not complete")
        self.aws("s3", "cp", str(folder / "backup.json"), f"{target}/backup.json", *options, raw=True)
        print(f"Copy in {target}")

    def expired_backups(self, keep):
        """Complete copies older than the newest ones. They are only reported: nothing is deleted here."""
        rows = self.aws("s3api", "list-objects-v2", "--bucket", self.backups).get("Contents", [])
        complete = sorted(row["Key"].split("/")[0] for row in rows if row["Key"].endswith("/backup.json"))
        return complete[:-keep]

    def backup(self, output, start=False, keep=3):
        output = outside_repository(output)
        if STAGES.index(self.state.get("stage", STAGES[0])) < STAGES.index("data"):
            raise SystemExit("This account has no databases to back up yet")
        vault, release = Vault(output), self.sealed()
        now = datetime.datetime.now(datetime.timezone.utc)
        stamp, began = now.strftime("%Y%m%dT%H%M%SZ"), time.monotonic()
        with self.running_database(start):
            writers = self.running_tasks()
            snapshots = self.snapshots(stamp)
            try:
                self.transfer_storage(True)
                dumps, inventory = self.read_databases((*DATABASES, *PROJECTIONS))
            finally:
                self.transfer_storage(False)
            self.wait_for_snapshots(*snapshots)
        for name, data in dumps.items():
            vault.write(f"db/{name}.dump", data)
        vault.write("inventory.json", json.dumps(inventory).encode())

        photos = self.aws("s3api", "list-objects-v2", "--bucket", self.photos).get("Contents", [])
        for photo in photos:
            name = "s3-reports/" + photo["Key"].replace("/", "__")
            kind = self.aws("s3api", "head-object", "--bucket", self.photos, "--key", photo["Key"])["ContentType"]
            data = self.aws("s3", "cp", f"s3://{self.photos}/{photo['Key']}", "-", "--only-show-errors", raw=True)
            tag = photo.get("ETag", "").strip('"')
            # The ETag of an object sent in one part is its MD5.
            if len(data) != photo["Size"] or (re.fullmatch(r"[a-f0-9]{32}", tag) and hashlib.md5(data).hexdigest() != tag):
                raise SystemExit("A photo was not downloaded completely")
            vault.write(name, data)
            vault.write(f"{name}.metadata.json", json.dumps({"ContentType": kind}).encode())

        rows = self.aws("ssm", "get-parameters-by-path", "--path", self.prefix, "--recursive", "--with-decryption")["Parameters"]
        vault.write("ssm/parameters.json", json.dumps(
            [{name: row[name] for name in ("Name", "Type", "Value")} for row in rows]).encode())
        states = [row["Key"] for row in self.aws("s3api", "list-objects-v2", "--bucket", self.state_bucket).get("Contents", [])
                  if not row["Key"].endswith(".tflock")]
        for key in states:
            vault.write("tfstate/" + key.replace("/", "__"),
                        self.aws("s3", "cp", f"s3://{self.state_bucket}/{key}", "-", "--only-show-errors", raw=True))
        if self.state.get("certificate_arn"):
            # AWS never gives the key of this certificate. The account keeps it, and a new account requests another one.
            certificate = self.aws("acm", "describe-certificate", "--certificate-arn", self.state["certificate_arn"])["Certificate"]
            vault.write("certificate.json", json.dumps(certificate).encode())
        vault.seal({"environment": self.environment, "photos": len(photos), "parameters": len(rows),
                    "release": release["release_id"] if release else self.state.get("release"),
                    "databases": {name: {"tables": len(tables), "rows": sum(count for count, _ in tables.values())}
                                  for name, tables in inventory.items()},
                    # With writers the databases are consistent one by one, but not between them or with Kafka.
                    "quiesced": writers == 0, "created": now.isoformat(timespec="seconds")})
        vault.verify()
        self.upload_backup(output, stamp)
        minutes = (time.monotonic() - began) / 60
        print(f"Backup verified in {output}: {len(dumps)} databases, {len(photos)} photos, {len(rows)} parameters and "
              f"{len(states)} state files, in {minutes:.1f} minutes.\n"
              "Keep the passphrase in another place: without it the backup is useless.")
        if writers:
            print(f"WARNING: {writers} service tasks were running. Stop them first for a backup before a teardown.")
        if old := self.expired_backups(keep):
            print(f"Backups beyond the newest {keep}, to delete by hand together with their snapshots: {', '.join(old)}")

    # --- Services ----------------------------------------------------------------------------------------------------
    def check_dns(self, outputs):
        """The certificate and the public name depend on an external DNS."""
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
            while records and time.monotonic() < deadline:
                time.sleep(15)
                status, records = pending()
        if records:
            raise Waiting("Publish these records in the external DNS, wait a few minutes and repeat the same command:\n  "
                          + "\n  ".join(f"CNAME  {name}  ->  {value}" for name, value in records.items())
                          + f"\nCertificate: {status}")

    def realm(self):
        wait_for(f"https://{self.state['host']}/auth/realms/huellamap/.well-known/openid-configuration", "Identity")
        config = self.outputs()["realm_task"]
        script("run-database-bootstrap").run_task(config, config["task_definition"], ("rds-ca", "reconcile"), 900)
        print("Realm ready")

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
        for path, expected in {"/": 200, "/auth/realms/huellamap": 200, "/api/reports": 200, "/api/search/reports": 200,
                               "/api/analytics/reports/summary": 401}.items():
            wait_for(host + path, path, expected)
        if self.plan("running"):
            raise SystemExit("The services answer, but a second plan still shows changes")
        print(f"{host} is ready. A second plan shows no changes.")

    def up(self, args):
        self.preflight()
        self.bucket(self.state_bucket, versions=True)
        state = self.load()
        installed = state.get("stage") == "running"
        vault = None
        if state.get("restore") == "pending" and not args.restore:
            raise SystemExit("This installation was started with --restore. Repeat the command with the same backup.")
        if args.restore and state.get("restore") != "done":
            if state and state.get("restore") is None:
                raise SystemExit("This installation started without a backup. A backup is only restored in a new installation.")
            vault = Vault(args.restore)
            vault.check()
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
        # Kept for the whole life of the installation: a new image would replace the hosts.
        ami = state.get("ami_id") or self.aws("ssm", "get-parameter", "--name", AMI)["Parameter"]["Value"]
        self.save(environment=self.environment, account=self.account, host=host, ami_id=ami, academy_lab_role=True,
                  **({"restore": "pending"} if vault else {}))

        self.secrets(vault)
        self.save(groq=bool(self.parameters([GROQ_KEY])))
        self.bucket(self.photos)
        self.init()
        if state.get("transfer_storage") and not vault:
            # A previous restore or backup was interrupted.
            self.transfer_storage(False)
        if not installed:
            self.apply("foundation")
        candidate = script("candidate-evidence").verify_archives(Path(args.release).resolve()) if args.release else None
        if vault and candidate and (manifest := vault.release()):
            same_release(candidate, manifest)
        if not self.use_sealed(candidate) and args.release:
            images, release = self.publish(args.release)
            self.save(images=images, release=release)
        if not installed:
            self.databases(vault)
            if vault:
                self.save(restore="done")
            self.apply("data")
            self.wait_for_parameters(DATA_PARAMETERS, "The data host")
            outputs = self.outputs()
            self.check_dns(outputs)
            self.save(certificate_arn=outputs["certificate_arn"])
            self.apply("identity")
            self.realm()
            self.apply("services")
            self.wait_for_parameters(BROKER_PARAMETERS, "The storage broker")
        self.migrate_reports()
        self.apply("running")
        # A load balancer that was created again has another address.
        self.check_dns(self.outputs())
        self.realm()
        self.verify()
        name = self.environment.upper()
        print(f"For the GitHub workflows:\n  gh variable set {name}_AWS_ACCOUNT_ID --body {self.account}\n"
              f"  gh variable set {name}_PUBLIC_HOST --body {host}")
        if not any(state.get("events", {}).values()):
            print("Events are off, so Search and Analytics receive nothing yet (docs/account-replacement.md).")

    def events(self, changes):
        if self.state.get("stage") != "running":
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("release").add_argument("--output", required=True)
    command = commands.add_parser("verify")
    command.add_argument("--input", required=True)
    command.add_argument("--rehearse", action="store_true", help="Also restore it in a local container. Needs Docker.")
    for name in ("up", "status", "events", "backup"):
        command = commands.add_parser(name)
        command.add_argument("--environment", choices=("qa", "prod"), required=True)
        command.add_argument("--account", required=True, help="Account that must own the active credentials.")
        command.add_argument("--yes", action="store_true", help="Apply the plans without asking.")
        if name == "up":
            command.add_argument("--host", help="Public name of the environment.")
            command.add_argument("--release", help="Folder with candidate.json, images/ and frontend.tgz.")
            command.add_argument("--restore", help="Folder of an encrypted backup. Only for a new installation.")
            command.add_argument("--academy-lab-role", action="store_true", help="Accept the shared roles of AWS Academy.")
        elif name == "events":
            command.add_argument("--set", action="append", required=True, metavar="NAME=on|off")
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
    account.preflight()
    if not account.load():
        raise SystemExit("This account has no installation")
    if args.command == "status":
        print(json.dumps(account.state, indent=2, sort_keys=True))
        return 0
    account.init()
    if args.command == "events":
        account.events(args.set)
    else:
        account.backup(args.output, args.start_database, args.keep)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
