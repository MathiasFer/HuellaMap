#!/usr/bin/env python3
"""Evidence for the reconstruction cycles of QA (HM-57). It never creates, changes or deletes an AWS resource.

Without AWS:
  budget     go or no-go for a session, from the balance that the lab page shows
  rehearse   separate a copy of the real Terraform state and plan the result against a fake local AWS
  compare    two captures: what must be identical, what may be regenerated, and what is missing
  summary    times, comparisons and balances of all the captures, as Markdown

With AWS (read only, except the two commands described here):
  capture    persistent resources, photos, secrets, services, public access and what costs money
             While QA runs, it also runs "data-host.sh verify" in the data host. That check writes nothing permanent.
  report     create one report with a photograph through the public API, or check it after a reconstruction

Captures hold no secret: the values of the parameters are stored as HMAC with a key derived from the backup passphrase.
"""
import argparse
import base64
import binascii
import concurrent.futures
import datetime
import hashlib
import hmac
import http.server
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import clean_account  # noqa: E402
import disposable  # noqa: E402

# --- Budget ----------------------------------------------------------------------------------------------------------
# List prices of us-east-1 in USD per hour. They are an estimate: the lab page has the real balance, hours later.
RATES = {
    "Fargate, 5 services": 2.75 * 0.04048 + 9.5 * 0.004445, "data host (t3.large)": 0.0832, "storage broker (2 t3.medium)": 0.0832,
    "RDS (db.t4g.micro)": 0.016, "3 load balancers": 3 * 0.0225, "10 public addresses": 0.05,
}
# Disks, snapshots, RDS storage, registry and buckets, per day.
IDLE = {"before the first teardown": 0.45, "down": 0.30}
MARGIN, EMERGENCY = 1.25, 1.50
# Minutes with everything running. The parts of a teardown or a reconstruction count in full, which is the worst case.
SESSIONS = {
    "A": {"inventory": 10, "separation": 15, "workflow input": 5, "down 1": 40, "up 1": 40, "verification 1": 30, "down 2": 40, "checks": 10},
    "B": {"inventory": 10, "up 2": 40, "verification 2": 30, "locks and rollback": 15, "down 3": 40, "checks": 10},
}


def session_cost(name):
    return round(sum(SESSIONS[name].values()) / 60 * sum(RATES.values()) * MARGIN, 2)


def budget(balance, session, days_before=0.0, days_between=1.0):
    """Every session must fit together with what follows it and the emergency reserve."""
    waiting = days_before * IDLE["before the first teardown" if session == "A" else "down"]
    steps = [(f"{days_before:g} days until session {session}", waiting), (f"session {session}", session_cost(session))]
    if session == "A":
        steps += [(f"{days_between:g} days down", days_between * IDLE["down"]), ("session B", session_cost("B"))]
    alone = waiting + session_cost(session) + EMERGENCY
    needed = sum(cost for _, cost in steps) + EMERGENCY
    left = balance
    print(f"Balance {balance:.2f} USD. Estimated {sum(RATES.values()):.2f} USD per hour with QA running, plus {MARGIN - 1:.0%} of margin.")
    for name, cost in steps:
        left -= cost
        print(f"  {name}: -{cost:.2f}, leaves {left:.2f}")
    print(f"  emergency reserve: {EMERGENCY:.2f}")
    if balance >= needed:
        print(f"GO: {balance - needed:.2f} USD above the {needed:.2f} that this needs")
        return 0
    if session == "A" and balance >= alone:
        print(f"NO-GO for two sessions: they need {needed:.2f}. Session A alone needs {alone:.2f}, but one cycle does not close HM-57")
        return 2
    print(f"NO-GO: it needs {needed:.2f} USD. Start nothing")
    return 1


# --- Offline rehearsal of the separation -----------------------------------------------------------------------------
class FakeAws(http.server.BaseHTTPRequestHandler):
    """The only answers that a plan without refresh needs. Any other request is refused and reported."""
    account, subnets, refused = "", {}, []

    def log_message(self, *_):
        pass

    def do_GET(self):
        self.answer(404, "")

    def do_POST(self):
        form = urllib.parse.parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode(errors="replace"))
        action = form.get("Action", [self.headers.get("X-Amz-Target", "unknown")])[0]
        ec2 = 'xmlns="http://ec2.amazonaws.com/doc/2016-11-15/"'
        if action == "GetCallerIdentity":
            self.answer(200, '<GetCallerIdentityResponse xmlns="https://sts.amazonaws.com/doc/2011-06-15/"><GetCallerIdentityResult>'
                             f"<Arn>arn:aws:sts::{self.account}:assumed-role/rehearsal/offline</Arn><UserId>offline</UserId>"
                             f"<Account>{self.account}</Account></GetCallerIdentityResult></GetCallerIdentityResponse>")
        elif action == "DescribeAvailabilityZones":
            rows = "".join(f"<item><zoneName>us-east-1{letter}</zoneName><zoneState>available</zoneState><zoneId>use1-az{number}</zoneId>"
                           "<regionName>us-east-1</regionName><zoneType>availability-zone</zoneType>"
                           "<optInStatus>opt-in-not-required</optInStatus></item>" for number, letter in enumerate("abcdef", 1))
            self.answer(200, f"<DescribeAvailabilityZonesResponse {ec2}><availabilityZoneInfo>{rows}</availabilityZoneInfo>"
                             "</DescribeAvailabilityZonesResponse>")
        elif action == "DescribeSubnets" and form.get("SubnetId.1", [""])[0] in self.subnets:
            row = self.subnets[form["SubnetId.1"][0]]
            self.answer(200, f"<DescribeSubnetsResponse {ec2}><subnetSet><item><subnetId>{row['id']}</subnetId><state>available</state>"
                             f"<vpcId>{row['vpc_id']}</vpcId><cidrBlock>{row['cidr_block']}</cidrBlock>"
                             f"<availabilityZone>{row['availability_zone']}</availabilityZone>"
                             f"<availabilityZoneId>{row['availability_zone_id']}</availabilityZoneId><ownerId>{self.account}</ownerId>"
                             "</item></subnetSet></DescribeSubnetsResponse>")
        else:
            self.refused.append(action)
            self.answer(400, "<Response><Errors><Error><Code>UnsupportedOffline</Code><Message>offline</Message></Error></Errors></Response>")

    def answer(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "text/xml")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body.encode())


def erase(folder):
    """Overwrite and delete. On an SSD the overwriting is not a guarantee, so the disk should also be encrypted."""
    for path in Path(folder).rglob("*"):
        # The providers are public programs of hundreds of megabytes.
        if path.is_file() and not path.is_symlink() and "providers" not in path.parts:
            try:
                size = path.stat().st_size
                path.chmod(0o600)
                with path.open("r+b") as stream:
                    stream.write(os.urandom(size))
                    stream.flush()
                    os.fsync(stream.fileno())
            except OSError:
                pass  # Deleting it is what matters, and that is checked below.
    for _ in range(5):
        shutil.rmtree(folder, ignore_errors=True)
        if not Path(folder).exists():
            return
        time.sleep(1)
    raise SystemExit(f"DELETE BY HAND NOW: {folder} still exists and holds a decrypted Terraform state")


class Rehearsal:
    PREFIX = "huellamap-rehearsal-"

    def __init__(self, vault, account, plugins=None):
        self.vault, self.account, self.plugins = vault, account, plugins

    def run(self):
        for left in Path(tempfile.gettempdir()).glob(self.PREFIX + "*"):
            print("Deleting the files of an interrupted rehearsal")
            erase(left)
        self.folder = Path(tempfile.mkdtemp(prefix=self.PREFIX))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeAws)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        # Nothing of the real AWS configuration reaches Terraform, so it cannot leave this computer.
        self.environment = {name: value for name, value in os.environ.items()
                            if not name.startswith(("AWS_", "TF_")) and name != "HUELLAMAP_BACKUP_PASSPHRASE"}
        self.environment |= {
            "AWS_ACCESS_KEY_ID": "offline", "AWS_SECRET_ACCESS_KEY": "offline", "AWS_EC2_METADATA_DISABLED": "true",
            "AWS_ENDPOINT_URL": f"http://127.0.0.1:{server.server_address[1]}", "AWS_MAX_ATTEMPTS": "1", "NO_PROXY": "127.0.0.1",
            "AWS_CONFIG_FILE": str(self.folder / "none"), "AWS_SHARED_CREDENTIALS_FILE": str(self.folder / "none"), "TF_IN_AUTOMATION": "1"}
        if self.plugins:
            self.environment["TF_PLUGIN_CACHE_DIR"] = str(self.plugins)
        try:
            return self.steps()
        finally:
            server.shutdown()
            server.server_close()
            erase(self.folder)
            print("The decrypted files were deleted")

    def terraform(self, folder, *args, accept=(0,)):
        result = subprocess.run(["terraform", f"-chdir={folder}", *args], capture_output=True, env=self.environment)
        if result.returncode not in accept:
            # Only the title and the line of code: the detail of an error can quote values of the state.
            text = re.sub(r"\x1b\[[0-9;]*m", "", result.stderr.decode(errors="replace"))
            titles = [f"{title} ({place})" for title, place in re.findall(r"Error: ([^\n]{1,160}).*?\bon (\S+ line \d+)", text, re.S)]
            refused = f". Requests that the fake AWS refused: {', '.join(sorted(set(FakeAws.refused)))}" if FakeAws.refused else ""
            raise SystemExit(f"terraform {args[0]} failed: {'; '.join(titles) or 'no message'}{refused}")
        return result

    def prepare(self, stack, values):
        folder = self.folder / "infrastructure/terraform/stacks" / stack
        (folder / "backend_override.tf").write_text('terraform {\n  backend "local" {}\n}\n', encoding="utf-8")
        (folder / "input.tfvars.json").write_text(json.dumps(values), encoding="utf-8")
        self.terraform(folder, "init", "-input=false", "-no-color")
        return folder

    def plan(self, folder, name, state, *options):
        """Changes of a stack against a local copy of its state."""
        (folder / f"{name}.tfstate").write_bytes(state)
        self.terraform(folder, "plan", "-input=false", "-no-color", "-refresh=false", "-lock=false", "-var-file=input.tfvars.json",
                       f"-state={name}.tfstate", f"-out={name}.tfplan", *options)
        return json.loads(self.terraform(folder, "show", "-json", f"{name}.tfplan").stdout)

    def steps(self):
        # The stacks also read the realm and the n8n files.
        for name in ("infrastructure", "automation", "services/identity-service/realm"):
            shutil.copytree(ROOT / name, self.folder / name, ignore=shutil.ignore_patterns(".terraform", "tests", "generated-*", "node_modules"))
        original = self.vault.read("tfstate/clean-platform__qa.tfstate")
        progress = json.loads(self.vault.read("tfstate/bootstrap__qa.json"))
        FakeAws.account, FakeAws.refused = self.account, []
        FakeAws.subnets = {item["attributes"]["id"]: item["attributes"] for row in json.loads(original)["resources"]
                           if row["type"] == "aws_subnet" and row["mode"] == "managed" for item in row["instances"]}

        def local(*args):
            self.terraform(self.folder, *args)
        platform, persistent, _ = disposable.split_state(original, self.folder, local)
        kept, rest = json.loads(persistent), json.loads(platform)
        serial = json.loads(original)["serial"]
        print(f"State serial {serial}: {len(disposable.content(kept))} persistent resources and {len(disposable.content(rest))} disposable. "
              "Together they are exactly the original")
        kinds = {}
        for kind, _ in disposable.content(kept):
            kinds[kind] = kinds.get(kind, 0) + 1
        print("  persistent: " + ", ".join(f"{count} {kind}" for kind, count in sorted(kinds.items())))

        settings = json.loads(clean_account.SETTINGS.read_text(encoding="utf-8"))
        document = self.plan(self.prepare("clean-persistent", clean_account.persistent_variables(settings, "qa", self.account, progress)),
                             "persistent", persistent)
        wrong = [f"{'/'.join(row['change']['actions'])} {row['address']}" for row in disposable.changes(document)
                 if row["type"] != "terraform_data" or row["change"]["actions"] != ["create"]]
        if wrong:
            raise SystemExit("NO-GO: the persistent resources would change: " + ", ".join(wrong))
        print("PASS: the plan of the persistent stack changes no resource")

        progress = {**progress, "persistent": document["planned_values"]["outputs"]["persistent"]["value"]}
        values = clean_account.variables(settings, "qa", self.account, progress, progress["stage"])
        balancers = {"aws_lb", "aws_lb_listener", "aws_lb_listener_rule"}
        without = {**rest, "resources": [row for row in rest["resources"] if row["type"] not in balancers]}
        folder = self.prepare("clean-platform", values)
        # What "down" plans after its backup, to switch off the deletion protection.
        unprotected = json.loads(json.dumps(values))
        unprotected["postgres_rds"] |= {"deletion_protection": False, "snapshot_identifier": "the-new-backup"}
        (folder / "database.tfvars.json").write_text(json.dumps(unprotected), encoding="utf-8")
        cases = {"as recorded": rest, "with the load balancers deleted, as in AWS today": without}
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            plans = {(label, kind): pool.submit(self.plan, folder, f"case-{number}-{kind}", json.dumps(state).encode(), *options)
                     for number, (label, state) in enumerate(cases.items()) for kind, options in (
                         ("apply", ()), ("destroy", ("-destroy",)),
                         ("database", ("-var-file=database.tfvars.json", f"-target={clean_account.DATABASE_ADDRESS}")))}
        for label in cases:
            rows = disposable.changes(plans[label, "apply"].result())
            wrong = [row["address"] for row in rows if row["type"] in disposable.PERSISTENT or (
                row["type"] in clean_account.PROTECTED and "delete" in row["change"]["actions"])]
            if wrong:
                raise SystemExit(f"NO-GO ({label}): resources that must stay would change: " + ", ".join(wrong))
            count = {}
            for row in rows:
                action = "/".join(row["change"]["actions"])
                count[action] = count.get(action, 0) + 1
            print(f"PASS: disposable stack {label}: no protected resource changes. Pending: {count or 'nothing'}")
            for row in rows:
                print(f"    {'/'.join(row['change']['actions'])} {row['address']}{disposable.reason(row)}")
            addresses = disposable.check_destroy(plans[label, "destroy"].result(), self.account, "qa", {
                "persistent": progress["persistent"], "certificate_arn": progress.get("certificate_arn")})
            released = disposable.check_database_release(plans[label, "database"].result(), clean_account.DATABASE_ADDRESS)
            print(f"PASS: before a teardown {label}, RDS changes only: {', '.join(sorted(released)) or 'nothing'}")
            print(f"PASS: a teardown {label} deletes {len(addresses)} resources, all of them disposable")
        return 0


# --- Capture ---------------------------------------------------------------------------------------------------------
# Every start of these hosts writes them again.
REGENERATED = {
    clean_account.HOST_READY: "the id of the current data host",
    clean_account.DATABASE_HOST: "the address of the verified database",
    "reports-service/ecs/BROKER_CLIENT_P12": "a new client identity, issued by the same CA",
    "reports-service/ecs/BROKER_STORE_PASSWORD": "the password of that identity",
}
# Reissued by the same CA only when the certificate is close to its expiry.
RENEWABLE = re.compile(rf"^kafka/(reports|search|analytics|{'|'.join(clean_account.INTEGRATION)})/(certificate|key)-pem$")


def fingerprints(rows, prefix, passphrase):
    key = hashlib.pbkdf2_hmac("sha256", passphrase.encode(), b"huellamap-validation", 200_000)
    return {row["Name"].removeprefix(prefix): hmac.new(key, row["Value"].encode(), hashlib.sha256).hexdigest() for row in rows}


def certificate_problems(values, data_host, moment):
    """The regenerated values may differ between cycles, so they are checked by what they must do."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.serialization import pkcs12
    problems = []

    def check(name, certificate, authority, key):
        try:
            certificate.verify_directly_issued_by(authority)
        except Exception:  # noqa: BLE001 - any reason means that this CA did not issue it
            problems.append(f"{name}: it was not issued by the CA of this environment")
        if not certificate.not_valid_before_utc <= moment < certificate.not_valid_after_utc:
            problems.append(f"{name}: it is not valid now")
        public = [item.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
                  for item in (key.public_key(), certificate.public_key())]
        if public[0] != public[1]:
            problems.append(f"{name}: the key does not belong to the certificate")

    if values.get(clean_account.HOST_READY, "").strip() != data_host:
        problems.append(f"{clean_account.HOST_READY}: it is not the current data host")
    try:
        authority = x509.load_pem_x509_certificate(values["kafka/ca-pem"].encode())
        for name in ("reports", "search", "analytics"):
            check(f"kafka/{name}", x509.load_pem_x509_certificate(values[f"kafka/{name}/certificate-pem"].encode()), authority,
                  serialization.load_pem_private_key(values[f"kafka/{name}/key-pem"].encode(), None))
        broker = "reports-service/ecs/BROKER_"
        key, certificate, _ = pkcs12.load_key_and_certificates(
            base64.b64decode(values[broker + "CLIENT_P12"]), values[broker + "STORE_PASSWORD"].encode())
        check(broker + "CLIENT_P12", certificate, x509.load_pem_x509_certificate(values[broker + "SERVER_CA"].encode()), key)
    except KeyError as missing:
        problems.append(f"{missing.args[0]}: it does not exist")
    except (ValueError, TypeError) as error:
        # The message of the library could quote the value.
        problems.append(f"a certificate or its key cannot be read ({type(error).__name__})")
    return problems


class Capture:
    def __init__(self, account):
        self.account, self.aws = account, account.aws
        self.checks = []
        # The sealed release decides what "up" installs. The progress file can name an older one until "up" writes it, because the
        # workflows do not: comparing it before and after would report a change that never happened.
        manifest = account.sealed()
        rows = [*manifest["services"], *manifest["projections"], manifest["web"]] if manifest else []
        recorded = account.state.get("images") or {}
        self.release = manifest["release_id"] if manifest else account.state.get("release")
        self.digests = {**recorded, **{row["name"]: row["digest"] for row in rows}}

    def check(self, name, action):
        """One result per check: a failure never hides the following ones."""
        try:
            detail = action()
            self.checks.append({"name": name, "passed": True, "detail": detail or ""})
        except (SystemExit, OSError, KeyError, ValueError, StopIteration) as error:
            if clean_account.script("academy_session").problem(str(error)):
                raise
            self.checks.append({"name": name, "passed": False, "detail": str(error).splitlines()[0][:300] if str(error) else type(error).__name__})
        row = self.checks[-1]
        print(f"{'PASS' if row['passed'] else 'FAIL'} {name}{': ' + row['detail'] if row['detail'] else ''}", flush=True)

    def persistent(self):
        """The whole account, not only what the state names: a second network must be visible."""
        aws, account = self.aws, self.account
        # Also the registries of a service that was turned off: "up" keeps them.
        new = [f"{name}-service" for name in clean_account.INTEGRATION if name in account.state.get("integration", {})]
        names = [f"{account.project}/{name}" for name in (*clean_account.SERVICES, *new, "web", "storage-renewer")]
        images = {}
        for name in names:
            images[name] = sorted({row["imageDigest"] for row in aws("ecr", "list-images", "--repository-name", name)["imageIds"]})
        certificates = {}
        for row in aws("acm", "list-certificates")["CertificateSummaryList"]:
            found = aws("acm", "describe-certificate", "--certificate-arn", row["CertificateArn"])["Certificate"]
            certificates[row["CertificateArn"]] = {name: found.get(name) for name in ("DomainName", "Status", "Serial", "NotAfter")}
        return {
            "networks": {row["VpcId"]: row["CidrBlock"] for row in aws("ec2", "describe-vpcs")["Vpcs"] if not row["IsDefault"]},
            "subnets": {row["SubnetId"]: [row["VpcId"], row["CidrBlock"], row["AvailabilityZone"]]
                        for row in aws("ec2", "describe-subnets")["Subnets"] if not row.get("DefaultForAz")},
            "data volume": {row["VolumeId"]: [row["Size"], row["VolumeType"], row["Encrypted"], row["AvailabilityZone"], row["CreateTime"]]
                            for row in aws("ec2", "describe-volumes")["Volumes"]
                            if {"Key": "Name", "Value": f"{account.names}-data"} in row.get("Tags", [])},
            "repositories": {row["repositoryName"]: [row["repositoryArn"], row["createdAt"]] for row in aws(
                "ecr", "describe-repositories", "--repository-names", *names)["repositories"]},
            "images": {f"{name}@{digest}": True for name, digests in images.items() for digest in digests},
            "certificates": certificates,
            "buckets": {row["Name"]: row["CreationDate"] for row in aws("s3api", "list-buckets")["Buckets"]
                        if row["Name"] in (account.photos, account.backups, account.state_bucket)},
            "database snapshots": {row["DBSnapshotIdentifier"]: row["Status"] for row in aws(
                "rds", "describe-db-snapshots", "--snapshot-type", "manual")["DBSnapshots"]},
            "volume snapshots": {row["SnapshotId"]: row["VolumeSize"] for row in aws(
                "ec2", "describe-snapshots", "--owner-ids", "self")["Snapshots"]},
            "photos": {row["Key"]: [row["ETag"], row["Size"]] for row in aws(
                "s3api", "list-objects-v2", "--bucket", account.photos).get("Contents", [])},
        }

    def costs(self):
        """What still costs money, whatever created it."""
        aws = self.aws
        volumes = aws("ec2", "describe-volumes")["Volumes"]
        addresses = aws("ec2", "describe-network-interfaces")["NetworkInterfaces"]
        return {
            "load balancers": [row["LoadBalancerName"] for row in aws("elbv2", "describe-load-balancers")["LoadBalancers"]],
            "databases": [f"{row['DBInstanceIdentifier']} ({row['DBInstanceStatus']})" for row in aws("rds", "describe-db-instances")["DBInstances"]],
            "hosts": [f"{row['InstanceId']} ({row['State']['Name']})" for group in aws("ec2", "describe-instances")["Reservations"]
                      for row in group["Instances"] if row["State"]["Name"] not in ("terminated", "shutting-down")],
            "clusters": aws("ecs", "list-clusters")["clusterArns"],
            "NAT gateways": [row["NatGatewayId"] for row in aws("ec2", "describe-nat-gateways")["NatGateways"] if row["State"] != "deleted"],
            "reserved addresses": [row["PublicIp"] for row in aws("ec2", "describe-addresses")["Addresses"]],
            "public addresses in use": sum(1 for row in addresses if row.get("Association", {}).get("PublicIp")),
            "volumes": {row["VolumeId"]: row["Size"] for row in volumes},
        }

    def services(self):
        aws, account = self.aws, self.account
        if wrong := sorted(name for name, digest in self.digests.items() if account.state["images"].get(name) != digest):
            raise SystemExit(f"The installed images are not the sealed ones: {', '.join(wrong)}")
        account.check_images()
        count = 0
        for cluster in (f"{account.names}-identity-fargate", f"{account.names}-reports"):
            names = aws("ecs", "list-services", "--cluster", cluster)["serviceArns"]
            for row in aws("ecs", "describe-services", "--cluster", cluster, "--services", *names)["services"]:
                if row["desiredCount"] < 1 or row["runningCount"] != row["desiredCount"] or len(row["deployments"]) != 1:
                    raise SystemExit(f"{row['serviceName']} is not stable: {row['runningCount']} of {row['desiredCount']} tasks")
                count += 1
        expected = len(clean_account.SERVICES) + 1 + len(clean_account.enabled(account.state))
        if count != expected:
            raise SystemExit(f"Expected {expected} ECS services and found {count}")
        return f"release {self.release}: the {count} ECS services are stable and use its digests"

    def balancers(self, minutes=8):
        """Every target must be healthy. A replaced task stays in "draining" for 5 minutes, so only that state is waited for."""
        rows = self.account.balancers()
        if len(rows) != 3:
            raise SystemExit(f"Expected 3 load balancers and found {len(rows)}")
        groups = [group for row in rows
                  for group in self.aws("elbv2", "describe-target-groups", "--load-balancer-arn", row["LoadBalancerArn"])["TargetGroups"]]
        started, waited = time.monotonic(), set()
        while True:
            count, leaving = 0, []
            for group in groups:
                name = group["TargetGroupName"]
                states = [target["TargetHealth"]["State"] for target in self.aws(
                    "elbv2", "describe-target-health", "--target-group-arn", group["TargetGroupArn"])["TargetHealthDescriptions"]]
                if "healthy" not in states or set(states) - {"healthy", "draining"}:
                    raise SystemExit(f"{name}: {states or 'no targets'}")
                count += states.count("healthy")
                if "draining" in states:
                    leaving.append(name)
            if not leaving:
                break
            waited.update(leaving)
            if time.monotonic() - started > minutes * 60:
                raise SystemExit(f"Still draining after {minutes} minutes: {', '.join(leaving)}")
            time.sleep(15)
        note = f". Waited {time.monotonic() - started:.0f} seconds for replaced tasks of {', '.join(sorted(waited))}" if waited else ""
        return f"3 load balancers, {count} healthy targets. They include the storage broker{note}"

    def data_host(self, minutes=5):
        """Kafka, Elasticsearch, n8n and its proxy, tested by the script of the host itself."""
        host = self.account.instance("data")["InstanceId"]
        command = self.aws("ssm", "send-command", "--document-name", "AWS-RunShellScript", "--instance-ids", host, "--parameters",
                           json.dumps({"commands": ["/bin/bash /opt/huellamap/data-host.sh verify"], "executionTimeout": ["240"]}))["Command"]["CommandId"]
        deadline = time.monotonic() + minutes * 60
        while True:
            time.sleep(5)
            row = self.aws("ssm", "get-command-invocation", "--command-id", command, "--instance-id", host, check=False) or {"Status": "Pending"}
            if row["Status"] not in ("Pending", "InProgress", "Delayed"):
                break
            if time.monotonic() > deadline:
                raise SystemExit("The check of the data host did not finish")
        passed = re.findall(r"^PASS (.+)$", row.get("StandardOutputContent", ""), re.M)
        if row["Status"] != "Success" or not passed:
            failed = re.findall(r"^ERROR: ([^:\n]+)", row.get("StandardErrorContent", ""), re.M)
            raise SystemExit(f"{len(passed)} checks passed, and then: {', '.join(failed) or row['Status']}")
        return f"{len(passed)} checks of Kafka, Elasticsearch and n8n"

    def restored(self):
        recovery = self.account.state.get("recovery")
        if not recovery:
            return "not rebuilt from a backup yet"
        if not recovery.get("verified"):
            raise SystemExit("The restored rows were not compared with the backup")
        return f"\"up\" compared every table with the backup {recovery['stamp']} before any service could write"

    def public(self):
        host = self.account.state["host"]
        balancer = self.account.outputs("platform")["gateway_public_alb_dns_name"]
        if not clean_account.resolve(host) & clean_account.resolve(balancer):
            raise SystemExit(f"{host} does not point to the current load balancer")
        result = clean_account.script("check-tls-expiry").inspect(host, host, 443, None, 10, 30, False)
        if result["status"] != "ok":
            raise SystemExit(f"The certificate has {result['daysRemaining']} days left")
        return f"{host} points to the current load balancer, {result['tlsVersion']}, certificate with {result['daysRemaining']} days left"

    def down(self):
        if left := self.account.leftovers():
            raise SystemExit("These resources should not exist: " + ", ".join(left))
        costs = self.record["costs"]
        for name in ("load balancers", "databases", "hosts", "NAT gateways", "reserved addresses"):
            if costs[name]:
                raise SystemExit(f"There are {name}: {costs[name]}")
        if costs["public addresses in use"]:
            raise SystemExit(f"{costs['public addresses in use']} public addresses are in use")
        expected = {self.account.state["persistent"]["data_volume_id"]}
        if set(costs["volumes"]) != expected:
            raise SystemExit(f"The only volume should be the one with the data: {sorted(costs['volumes'])}")
        return "no load balancer, database, host or address. Only the data volume, snapshots, registry and buckets remain"

    def closed(self):
        if not self.account.fenced():
            raise SystemExit("An older workflow could create a second environment")
        return "Terraform refuses the old state path"

    def run(self, label, passphrase, balance=None):
        account, state = self.account, self.account.state
        lifecycle = state.get("lifecycle", "not separated")
        rows = self.aws("ssm", "get-parameters-by-path", "--path", account.prefix, "--recursive", "--with-decryption")["Parameters"]
        values = {row["Name"].removeprefix(account.prefix): row["Value"] for row in rows}
        self.record = {
            "label": label, "time": clean_account.now().isoformat(timespec="seconds"), "account": account.account, "lifecycle": lifecycle,
            "release": self.release, "digests": self.digests, "balance": balance, "timings": state.get("timings", []),
            "backup": (state.get("recovery") or {}).get("stamp"), "persistent": self.persistent(), "costs": self.costs(),
            "parameters": fingerprints(rows, account.prefix, passphrase)}
        if state.get("persistent"):
            self.check("old state path", self.closed)
        if lifecycle == "up":
            account.init("platform")
            data_host = account.instance("data")["InstanceId"]

            def regenerated():
                if problems := certificate_problems(values, data_host, clean_account.now()):
                    raise SystemExit("; ".join(problems))
                return "the regenerated ones are valid and belong to this environment"
            self.check("restored data", self.restored)
            self.check("services and images", self.services)
            self.check("load balancers and storage broker", self.balancers)
            self.check("secrets and certificates", regenerated)
            self.check("Kafka, Elasticsearch and n8n", self.data_host)
            self.check("DNS and HTTPS", self.public)
        elif lifecycle == "down":
            self.check("destroyed, not stopped", self.down)
        self.record["checks"] = self.checks
        return self.record


# --- Comparison ------------------------------------------------------------------------------------------------------
def backup_bucket(account):
    return clean_account.Account("qa", account).backups


# Configuration of the data host in the bucket of the photos. Terraform creates it with the host and deletes it with the host.
HOST_FILES = re.compile(r"platform/data-host-[0-9a-f]{12}\.json\.gz")


def compare(before, after):
    """(problems, notes). New photos, snapshots and images are normal. Nothing may disappear or change."""
    problems, notes = [], []
    if before["account"] != after["account"]:
        return ["The captures belong to different accounts"], notes
    unique = ("networks", "subnets", "data volume", "repositories", "certificates", "buckets")
    for kind, rows in before["persistent"].items():
        found = after["persistent"][kind]
        for name, value in rows.items():
            if name not in found and kind == "photos" and after["lifecycle"] == "down" and HOST_FILES.fullmatch(name):
                notes.append(f"{name} was destroyed with the data host; it is configuration, not a photo")
            elif name not in found:
                problems.append(f"{kind}: {name} disappeared")
            elif found[name] != value:
                problems.append(f"{kind}: {name} changed")
        added = sorted(set(found) - set(rows))
        first = backup_bucket(after["account"])
        if kind == "buckets" and first in added and not before.get("backup") and after.get("backup"):
            # The first "down" of an account creates it. Any other bucket, or this one at another moment, is still a problem.
            added.remove(first)
            notes.append(f"buckets: {first} was created by the first backup, {after['backup']}")
        if added and kind in unique:
            problems.append(f"{kind}: there are new ones, {', '.join(added)}")
        elif added:
            notes.append(f"{kind}: {len(added)} new")
    for name in ("release", "digests"):
        if before[name] != after[name]:
            problems.append(f"The {name} changed")
    old, new = before["parameters"], after["parameters"]
    for name in sorted(set(old) | set(new)):
        if name not in new:
            problems.append(f"secret {name} disappeared")
        # Only these: an environment installed before they existed does not have them. The others always existed.
        elif name not in old and name in (clean_account.HOST_READY, clean_account.DATABASE_HOST):
            notes.append(f"secret {name} was created: {REGENERATED[name]}")
        elif name not in old:
            problems.append(f"secret {name} is new and nobody classified it")
        elif old[name] != new[name]:
            if name in REGENERATED:
                notes.append(f"secret {name} was regenerated: {REGENERATED[name]}")
            elif RENEWABLE.match(name):
                notes.append(f"secret {name} was renewed by the same CA")
            else:
                problems.append(f"secret {name} changed and must not")
    # The captures of a running QA prove that the regenerated values work.
    problems += [f"{after['label']}: {row['name']}: {row['detail']}" for row in after["checks"] if not row["passed"]]
    return problems, notes


def read_captures(folder):
    return sorted((json.loads(path.read_text(encoding="utf-8")) for path in Path(folder).glob("capture-*.json")), key=lambda row: row["time"])


# Minutes. The owner revised them on 2026-12-24 (docs/hm-57-acceptance-criteria.md). Earlier operations keep the target they had.
TARGETS_REVISED = "2026-12-25T01:07:00+00:00"
TARGETS = {"up": 45, "down": 35}


def target(operation, finished):
    return TARGETS.get(operation, 30) if clean_account.moment(finished) > clean_account.moment(TARGETS_REVISED) else 30


def summary(folder):
    rows = read_captures(folder)
    if not rows:
        raise SystemExit("There are no captures")
    lines = ["# HM-57: measured cycles", "", "| Capture | QA | Checks | Against the previous one | Balance |", "|---|---|---|---|---|"]
    for number, row in enumerate(rows):
        failed = [item["name"] for item in row["checks"] if not item["passed"]]
        problems = compare(rows[number - 1], row)[0] if number else []
        lines.append(f"| {row['label']} ({row['time'][:16]}) | {row['lifecycle']} | "
                     f"{'FAIL: ' + ', '.join(failed) if failed else str(len(row['checks'])) + ' passed'} | "
                     f"{'-' if not number else 'FAIL: ' + '; '.join(problems) if problems else 'identical'} | "
                     f"{'-' if row['balance'] is None else format(row['balance'], '.2f')} |")
    timings = {(row["operation"], row["finished"]): row for capture in rows for row in capture["timings"]}
    lines += ["", "| Operation | Finished | Minutes | Target | Result | Steps |", "|---|---|---|---|---|---|"]
    for (operation, finished), row in sorted(timings.items(), key=lambda item: item[0][1]):
        lines.append(f"| {operation} | {finished[:16]} | {row['minutes']} | {target(operation, finished)} | "
                     f"{'met' if row['minutes'] <= target(operation, finished) else 'NOT met'} | "
                     f"{', '.join(f'{name} {value}' for name, value in row['steps'].items())} |")
    balances = [row for row in rows if row["balance"] is not None]
    for one, two in zip(balances, balances[1:]):
        hours = (clean_account.moment(two["time"]) - clean_account.moment(one["time"])).total_seconds() / 3600
        spent = one["balance"] - two["balance"]
        idle = " while QA was down" if one["lifecycle"] == two["lifecycle"] == "down" else ""
        lines += ["", f"From {one['label']} to {two['label']}: {spent:.2f} USD in {hours:.1f} hours{idle}"
                     + (f", {spent / hours * 24:.2f} USD per day." if idle and hours >= 1 else ".")]
    lines += ["", "Pending, not validated here: bastion access (HM-56), the university name (external DNS authorization) and a rollback between two releases sealed after the separation."]
    return "\n".join(lines) + "\n"


# --- One report with a photograph --------------------------------------------------------------------------------------
def photograph(seed):
    """A small PNG that no other report has."""
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", binascii.crc32(name + data) & 0xFFFFFFFF)
    side, noise = 64, b""
    while len(noise) < side * side:
        noise += hashlib.sha256(f"{seed}{len(noise)}".encode()).digest()
    rows = b"".join(b"\0" + noise[line * side:(line + 1) * side] for line in range(side))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def live_client():
    """The sign-in and the requests of the End-to-End tests."""
    folder = ROOT / "tests/e2e"
    sys.path.insert(0, str(folder))
    spec = importlib.util.spec_from_file_location("reports_e2e", folder / "test_reports_api_e2e.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Report:
    def __init__(self, origin, file, client):
        if urllib.parse.urlsplit(origin).scheme != "https":
            raise SystemExit("The public address must use HTTPS")
        self.origin, self.file, self.client = origin.rstrip("/"), Path(file), client

    def signed_in(self, action):
        user, password = (os.environ.get(f"QA_E2E_USER_A_{name}", "") for name in ("USERNAME", "PASSWORD"))
        if not user or not password:
            raise SystemExit("Set QA_E2E_USER_A_USERNAME and QA_E2E_USER_A_PASSWORD")
        oidc, issuer = self.client.oidc, self.origin + "/auth/realms/huellamap"
        with urllib.request.urlopen(issuer + "/.well-known/openid-configuration", timeout=20) as response:
            discovery = json.loads(response.read())
        callback = http.server.HTTPServer(("127.0.0.1", urllib.parse.urlsplit(oidc.REDIRECT_URI).port), oidc.CallbackHandler)
        threading.Thread(target=callback.serve_forever, daemon=True).start()
        try:
            tokens, _ = oidc.submit_authorization("login", discovery, issuer, user, password, None)
            try:
                return action(tokens["access_token"])
            finally:
                oidc.logout_and_assert_refresh_revoked(discovery, tokens["refresh_token"])
        finally:
            callback.shutdown()
            callback.server_close()

    def create(self):
        if self.file.exists():
            raise SystemExit(f"{self.file} already has a report. The second cycle must check that one, not another")
        seed = "hm57" + secrets.token_hex(6)
        image = photograph(seed)
        valid = clean_account.now() + datetime.timedelta(days=30)
        report = {"type": "SIGHTED", "species": "DOG", "sex": "UNKNOWN", "size": "Medium", "ageRange": "Adult", "colors": ["brown"],
                  "description": f"Automated HM-57 reconstruction report {seed}; not a real animal report.",
                  "validUntil": valid.isoformat(timespec="seconds").replace("+00:00", "Z"), "locality": f"HM57-{seed}"}

        def action(token):
            body, kind = self.client.multipart_report(report, image)
            status, content, _ = self.client.request(self.origin + "/api/reports", "POST", token, body, kind)
            self.client.assert_status(status, 201, "Create the report", content)
            created = json.loads(content)
            # Written first: if the next check fails, the report is still known.
            self.save({"id": created["id"], "image": created["images"][0]["id"], "seed": seed,
                       "sha256": hashlib.sha256(image).hexdigest()})
            self.save({**self.load(), "report": self.fetch(token)})
        self.signed_in(action)
        print(f"PASS: report {self.load()['id']} and its photograph are stored")

    def save(self, value):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(json.dumps(value, indent=2), encoding="utf-8")

    def load(self):
        return json.loads(self.file.read_text(encoding="utf-8"))

    def fetch(self, token):
        """The report as the API returns it, after checking the bytes of its photograph."""
        saved, address = self.load(), f"{self.origin}/api/reports/{self.load()['id']}"
        status, report = self.client.json_request(address, token=token)
        self.client.assert_status(status, 200, "Read the report")
        status, image, _ = self.client.request(f"{address}/images/{saved['image']}", token=token)
        self.client.assert_status(status, 200, "Read the photograph")
        if hashlib.sha256(image).hexdigest() != saved["sha256"] or image != photograph(saved["seed"]):
            raise SystemExit("FAIL: the photograph is not the original one")
        return report

    def check(self, projections, wait=180):
        saved = self.load()
        if "report" not in saved:
            raise SystemExit("The creation of this report was not finished, so it proves nothing")
        found = self.signed_in(self.fetch)
        if changed := sorted(name for name in set(saved["report"]) | set(found) if saved["report"].get(name) != found.get(name)):
            raise SystemExit("FAIL: these fields of the report changed: " + ", ".join(changed))
        print(f"PASS: report {saved['id']} is identical and its photograph has the same bytes")
        if projections:
            deadline = time.monotonic() + wait
            while True:
                status, page = self.client.json_request(f"{self.origin}/api/search/reports?q={saved['seed']}&page=0&size=10")
                if status == 200 and [row["id"] for row in page["items"]] == [saved["id"]]:
                    print("PASS: Search returns it exactly once")
                    return
                if time.monotonic() > deadline:
                    raise SystemExit("FAIL: Search does not return the report")
                time.sleep(5)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("budget")
    command.add_argument("--balance", type=float, required=True, help="Remaining USD that the lab page shows.")
    command.add_argument("--session", choices=sorted(SESSIONS), default="A")
    command.add_argument("--days-before", type=float, default=0, help="Days until that session starts.")
    command.add_argument("--days-between", type=float, default=1, help="Days between both sessions.")
    command = commands.add_parser("rehearse")
    command.add_argument("--backup", required=True, help="Folder of the encrypted backup.")
    command.add_argument("--plugins", help="Folder that keeps the public Terraform providers between runs.")
    command = commands.add_parser("capture")
    command.add_argument("--account", required=True)
    command.add_argument("--label", required=True, help="For example before-down-1.")
    command.add_argument("--output", required=True, help="Folder outside the repository.")
    command.add_argument("--balance", type=float)
    command = commands.add_parser("compare")
    command.add_argument("before")
    command.add_argument("after")
    command = commands.add_parser("summary")
    command.add_argument("folder")
    command = commands.add_parser("report")
    command.add_argument("action", choices=("create", "check"))
    command.add_argument("--file", required=True, help="Kept between both sessions.")
    command.add_argument("--origin", default="https://qa.huellamap.dynv6.net")
    command.add_argument("--search", action="store_true", help="It must also be in Search. Only with the events active.")
    args = parser.parse_args(argv)
    if args.command == "budget":
        return budget(args.balance, args.session, args.days_before, args.days_between)
    if args.command == "rehearse":
        vault = clean_account.Vault(args.backup)
        vault.check()
        if args.plugins:
            Path(args.plugins).mkdir(parents=True, exist_ok=True)
        target = clean_account.script("deployment_target").load("qa")["account_id"]
        return Rehearsal(vault, target, args.plugins and Path(args.plugins).resolve()).run()
    if args.command == "compare":
        problems, notes = compare(*(json.loads(Path(name).read_text(encoding="utf-8")) for name in (args.before, args.after)))
        print("\n".join([*(f"note: {row}" for row in notes), *(f"FAIL: {row}" for row in problems)]
                        or ["identical"]))
        print("NO-GO" if problems else "GO: nothing was lost and nothing changed that must stay")
        return 1 if problems else 0
    if args.command == "summary":
        print(summary(args.folder), end="")
        return 0
    if args.command == "report":
        report = Report(args.origin, args.file, live_client())
        report.create() if args.action == "create" else report.check(args.search)
        return 0
    if not re.fullmatch(r"[a-z0-9-]{1,40}", args.label):
        raise SystemExit("Use lowercase letters, numbers and hyphens in --label")
    folder = clean_account.outside_repository(args.output) if not Path(args.output).exists() else Path(args.output).resolve()
    if folder.is_relative_to(ROOT):
        raise SystemExit("Use a folder outside the repository")
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / f"capture-{args.label}.json"
    if file.exists():
        raise SystemExit(f"{file} already exists. Evidence is never overwritten: use another label")
    account = clean_account.Account("qa", args.account)
    account.preflight("terraform")
    if not account.load():
        raise SystemExit("This account has no installation")
    record = Capture(account).run(args.label, clean_account.Vault(folder).passphrase, args.balance)
    file.write_text(json.dumps(record, indent=2, sort_keys=True), encoding="utf-8")
    print(f"Saved in {file}")
    return 0 if all(row["passed"] for row in record["checks"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
