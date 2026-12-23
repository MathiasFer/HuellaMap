"""Offline tests for scripts/clean_account.py: several simulated accounts, empty state and interrupted runs.

The second class checks the generated Terraform input with a mocked provider. It needs an initialized clean-platform
stack and only runs with CLEAN_ACCOUNT_TERRAFORM=1.
"""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import urllib.parse

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import clean_account  # noqa: E402

FIRST, SECOND = "123456789012", "210987654321"
SETTINGS = json.loads(clean_account.SETTINGS.read_text(encoding="utf-8"))
CONTENT = {name: "sha256:" + hashlib.sha256(name.encode()).hexdigest() for name in (*clean_account.SERVICES, "web", "storage-renewer")}
LEVELS = ("data_host", "identity_ecs", "web_ecs", "events")


def archive(names, dump, damage=None):
    """What the backup task uploads."""
    files = {f"{name}.tsv": f"public.{name}_table\t2\t{hashlib.md5(name.encode()).hexdigest()}\n".encode() for name in names}
    if dump:
        files |= {f"{name}.dump": b"PGDMP " + name.encode() for name in names}
    files["SHA256SUMS"] = "".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in files.items()).encode()
    files |= damage or {}
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as tar:
        for name, data in files.items():
            item = tarfile.TarInfo(name)
            item.size = len(data)
            tar.addfile(item, io.BytesIO(data))
    return output.getvalue()


class Interrupted(BaseException):
    """The computer stops: nothing after this call runs."""


class World:
    """AWS accounts, Docker, Terraform and gpg as seen from their command lines."""

    def __init__(self):
        self.active, self.accounts, self.valid, self.dns = FIRST, {}, True, False
        self.calls, self.stop_at, self.tagged, self.applied = 0, None, {}, []
        self.damage, self.dns_records, self.dns_calls = None, {}, []
        self.reset()

    def reset(self):
        self.local_backend = {}

    @property
    def here(self):
        return self.accounts.setdefault(self.active, {
            "buckets": {}, "parameters": {}, "images": {}, "state": {}, "tasks": [], "login": False, "reports": None,
            "database": "available", "snapshots": [], "power": [], "running": []})

    def run(self, command, input=None, **options):
        self.calls += 1
        if self.calls == self.stop_at:
            raise Interrupted
        command = [str(part) for part in command]
        output, code = getattr(self, command[0])(command[1:], input, options)
        if options.get("text") and isinstance(output, bytes):
            output = output.decode()
        result = subprocess.CompletedProcess(command, code, output, "" if options.get("text") else b"")
        if options.get("check") and code:
            raise subprocess.CalledProcessError(code, command)
        return result

    def gpg(self, arguments, data, _options):
        passphrase, data = data.split(b"\n", 1)
        mark = hashlib.sha256(passphrase).digest()
        if "--symmetric" in arguments:
            return mark + data[::-1], 0
        return (data[32:][::-1], 0) if data.startswith(mark) else (b"", 2)

    def docker(self, arguments, data, _options):
        here = self.here
        if arguments[0] == "login":
            assert data == b"registry-password" and arguments[-1].startswith(self.active)
            here["login"] = True
        elif arguments[0] == "logout":
            here["login"] = False
        elif arguments[0] == "load":
            return f"Loaded image: {Path(arguments[-1]).stem}:candidate\n".encode(), 0
        elif arguments[0] == "tag":
            self.tagged[arguments[2]] = arguments[1].split(":")[0]
        elif arguments[0] == "build":
            self.tagged[arguments[arguments.index("-t") + 1]] = "storage-renewer"
        elif arguments[0] == "push":
            registry, repository = arguments[-1].split("/", 1)
            assert here["login"] and registry.startswith(self.active)
            repository, tag = repository.split(":")
            assert (repository, tag) not in here["images"], "an existing image was pushed again"
            here["images"][repository, tag] = CONTENT[self.tagged[arguments[-1]]]
        return b"", 0

    def terraform(self, arguments, _data, options):
        folder = options["env"]["TF_DATA_DIR"]
        operation, rest = arguments[1], arguments[2:]
        option = {part.split("=", 1)[0]: part.split("=", 1)[1] for part in rest if "=" in part}
        if operation == "init":
            backend = dict(re.findall(r'^(\w+) = (.+)$', Path(option["-backend-config"]).read_text(), re.M))
            assert json.loads(backend["allowed_account_ids"]) == [self.active] and self.active in backend["bucket"]
            assert json.loads(backend["bucket"]) in self.here["buckets"]
            self.local_backend[folder] = json.loads(backend["key"])
            return b"", 0
        key = self.local_backend[folder]
        current = self.here["state"].get(key, {})
        if operation == "plan":
            wanted = json.loads(Path(option["-var-file"]).read_text(encoding="utf-8"))
            assert wanted["expected_account_id"] == self.active
            for level in LEVELS[:3]:
                assert level in wanted or level not in current, f"{level} would be deleted"
            assert wanted["database_restore_storage"] is False
            Path(option["-out"]).write_text(json.dumps(wanted), encoding="utf-8")
            return b"", 2 if wanted != current else 0
        if operation == "show":
            return json.dumps({"resource_changes": self.changes}).encode(), 0
        if operation == "apply":
            wanted = json.loads(Path(rest[-1]).read_text(encoding="utf-8"))
            self.here["state"][key] = wanted
            self.applied.append(wanted)
            prefix = f"/huellamap/{wanted['environment']}/"
            published = (clean_account.DATA_PARAMETERS if "data_host" in wanted else ()) + (
                clean_account.BROKER_PARAMETERS if "storage_broker" in wanted else ())
            for name in published:
                self.here["parameters"].setdefault(prefix + name, "published by the host")
            if "reports_ecs_intermediary" in wanted:
                self.here["reports"] = wanted["reports_ecs_intermediary"]["desired_count"]
                self.here["reports_image"] = wanted["release_images"]["reports-service"]
            return b"", 0
        assert operation == "output"
        task = {"account": self.active, "region": "us-east-1", "cluster": "jobs", "subnets": ["subnet-1"], "security_group": "sg-1"}
        arn = f"arn:aws:ecs:us-east-1:{self.active}:task-definition/"
        return json.dumps({name: {"value": value} for name, value in {
            "database_bootstrap": {**task, "task_definition": arn + "database:1", "backup_task": arn + "database-backup:1",
                                   "transfer_bucket": None},
            "realm_task": {**task, "task_definition": arn + "realm:1"},
            "certificate_arn": f"arn:aws:acm:us-east-1:{self.active}:certificate/one",
            "certificate_dns_records": [{"type": "CNAME", "name": "_check.example.org", "value": "_x.acm-validations.aws"}],
            "gateway_public_alb_dns_name": "balancer.example",
        }.items()}).encode(), 0

    changes = [{"address": "aws_ecs_service.one", "type": "aws_ecs_service", "change": {"actions": ["update"]}}]

    def aws(self, arguments, data, _options):
        if not self.valid:
            return b"", 255
        while arguments[0].startswith("--"):
            arguments = arguments[2:]
        here, buckets = self.here, self.here["buckets"]
        operation, rest = arguments[1], arguments[2:]
        option = {rest[i]: rest[i + 1] for i in range(len(rest) - 1) if rest[i].startswith("--")}
        answer, code = {}, 0
        bucket = option.get("--bucket")
        if operation == "get-caller-identity":
            answer = {"Account": self.active}
        elif operation == "export-credentials":
            answer = {"AccessKeyId": "AKIAEXAMPLE", "SecretAccessKey": "secret", "SessionToken": "token"}
        elif operation == "head-bucket":
            code = 0 if bucket in buckets else 254
        elif operation == "create-bucket":
            assert self.active in bucket
            buckets[bucket] = {}
        elif operation == "delete-bucket":
            assert not buckets.pop(bucket)
        elif operation == "list-objects-v2":
            answer = {"Contents": [{"Key": key, "Size": len(value[0])} for key, value in buckets[bucket].items()
                                   if key.startswith(option.get("--prefix", ""))]}
        elif operation == "list-object-versions":
            answer = {"Versions": list(buckets[bucket])}
        elif operation == "describe-db-instances":
            answer = {"DBInstances": [{"DBInstanceStatus": here["database"]}]}
        elif operation in ("start-db-instance", "stop-db-instance"):
            here["power"].append(operation)
            here["database"] = "available" if operation.startswith("start") else "stopped"
        elif operation == "describe-volumes":
            answer = {"Volumes": [{"VolumeId": "vol-1"}]}
        elif operation == "create-db-snapshot":
            assert here["database"] == "available"
            here["snapshots"].append(option["--db-snapshot-identifier"])
        elif operation == "create-snapshot":
            here["snapshots"].append("snap-1")
            answer = {"SnapshotId": "snap-1"}
        elif operation == "describe-db-snapshots":
            answer = {"DBSnapshots": [{"Status": "available", "Encrypted": True}]}
        elif operation == "describe-snapshots":
            answer = {"Snapshots": [{"State": "completed", "Encrypted": True}]}
        elif operation == "get-parameters-by-path":
            answer = {"Parameters": [{"Name": name, "Type": "SecureString", "Value": value, "Version": 1}
                                     for name, value in here["parameters"].items() if name.startswith(option["--path"])]}
        elif operation == "head-object":
            answer = {"ContentType": buckets[bucket][option["--key"]][1]}
        elif operation == "get-public-access-block":
            answer = {"PublicAccessBlockConfiguration": dict.fromkeys("abcd", True)}
        elif operation == "get-bucket-encryption":
            answer = {"ServerSideEncryptionConfiguration": {"Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms"}}]}}
        elif arguments[0] == "s3" and operation == "cp":
            source, target = rest[0], rest[1]
            if "--recursive" in rest:
                name, key = target[5:].split("/", 1)
                for path in Path(source).rglob("*"):
                    if path.is_file() and path.name != option["--exclude"]:
                        buckets[name][f"{key}/{path.relative_to(source).as_posix()}"] = (path.read_bytes(), None)
                return b"", 0
            if target == "-":
                name, key = source[5:].split("/", 1)
                return buckets[name][key][0], 0
            name, key = target[5:].split("/", 1)
            buckets[name][key] = (data if source == "-" else Path(source).read_bytes(), option.get("--content-type"))
            return b"", 0
        elif arguments[0] == "s3" and operation == "rm":
            buckets[rest[0][5:].split("/")[0]].clear()
            return b"", 0
        elif operation == "presign":
            return f"https://s3.example/{rest[0][5:]}?X-Amz-Signature=x".encode(), 0
        elif operation == "describe-parameters":
            wanted = json.loads(option["--parameter-filters"])[0]["Values"]
            answer = {"Parameters": [{"Name": name, "Type": "SecureString"} for name in wanted if name in here["parameters"]]}
        elif operation == "put-parameter":
            payload = json.loads(Path(option["--cli-input-json"].removeprefix("file://")).read_text(encoding="utf-8"))
            assert payload["Name"] not in here["parameters"]
            here["parameters"][payload["Name"]] = payload["Value"]
        elif operation == "get-parameter":
            answer = {"Parameter": {"Value": "ami-0123456789abcdef0" if option["--name"] == clean_account.AMI
                                    else here["parameters"][option["--name"]]}}
        elif operation == "get-authorization-token":
            answer = {"authorizationData": [{"authorizationToken": "QVdTOnJlZ2lzdHJ5LXBhc3N3b3Jk"}]}
        elif operation == "batch-get-image":
            kind, wanted = option["--image-ids"].split("=")
            repository = option["--repository-name"]
            image = here["images"].get((repository, wanted)) if kind == "imageTag" else next(
                (digest for (name, _), digest in here["images"].items() if (name, digest) == (repository, wanted)), None)
            answer = {"images": [{"imageId": {"imageDigest": image}, "imageManifest": json.dumps({"config": {"digest": image}})}] if image else []}
        elif operation == "describe-certificate":
            answer = {"Certificate": {"Status": "ISSUED" if self.dns else "PENDING_VALIDATION"}}
        elif operation == "list-tasks":
            answer = {"taskArns": here["running"] if "--desired-status" in option else []}
        elif operation == "run-task":
            request = json.loads(option["--cli-input-json"])
            name = request["taskDefinition"].rsplit("/", 1)[1].split(":")[0]
            overrides = request["overrides"]["containerOverrides"]
            values = {item["name"]: item["value"] for entry in overrides for item in entry["environment"]}
            here["tasks"].append((name, json.loads(values.get("RESTORE_DUMPS", "[]"))))
            if "UPLOAD" in values:
                assert len(option["--cli-input-json"]) < 8192 and here["database"] == "available"
                parts = urllib.parse.urlsplit(values["UPLOAD"])
                buckets[parts.netloc.split(".")[0]][parts.path[1:]] = (
                    archive(values["DATABASES"].split(), values["DUMP"] == "1", self.damage), None)
            answer = {"tasks": [{"taskArn": name}], "failures": []}
        elif operation == "describe-tasks":
            names = ("fetch", "bootstrap", "dump", "upload", "rds-ca", "reconcile")
            answer = {"tasks": [{"lastStatus": "STOPPED", "containers": [{"name": name, "exitCode": 0} for name in names]}]}
        elif operation == "get-bucket-versioning":
            answer = {}
        return json.dumps(answer).encode(), code

    def urlopen(self, address, timeout=None):
        assert timeout
        parts = urllib.parse.urlsplit(address if isinstance(address, str) else address.full_url)
        body, status = b"", 200
        if parts.netloc == "s3.example":
            bucket, key = parts.path[1:].split("/", 1)
            body = self.here["buckets"][bucket][key][0]
        elif parts.netloc == "dynv6.com":
            return self.dynv6(address, parts.path.removeprefix("/api/v2"))
        elif parts.path == "/api/analytics/reports/summary":
            raise clean_account.urllib.error.HTTPError(address, 401, "", {}, io.BytesIO())
        response = io.BytesIO(body)
        response.status = status
        return response

    def dynv6(self, request, path):
        assert request.headers["Authorization"] == "Bearer dns-token"
        method = request.get_method()
        body = json.loads(request.data) if request.data else None
        if path.startswith("/zones/by-name/"):
            if path != "/zones/by-name/example.org":
                raise clean_account.urllib.error.HTTPError(path, 404, "", {}, io.BytesIO())
            answer = {"id": 7, "name": "example.org"}
        elif method == "GET":
            answer = [{"id": key, **row} for key, row in self.dns_records.items()]
        elif method == "POST":
            self.dns_calls.append(body)
            self.dns_records[len(self.dns_records) + 1] = answer = body
        else:
            assert method == "PATCH"
            self.dns_calls.append(body)
            answer = self.dns_records[int(path.rsplit("/", 1)[1])]
            answer.update(body)
        self.dns = any(row["name"] == "map" and row["data"] == "balancer.example." for row in self.dns_records.values())
        response = io.BytesIO(json.dumps(answer).encode())
        response.status = 200
        return response

    def resolve(self, name):
        return {"192.0.2.1"} if self.dns or name == "balancer.example" else set()

    def migrate(self, _arguments, _manifest, image):
        assert image.startswith(self.active)
        self.here["tasks"].append(("migration", image))
        return 0


class CleanAccountTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root, self.world = Path(temp.name), World()
        self.release = self.root / "release"
        self.release.mkdir()
        candidate = {"head_sha": "a" * 40, "frontend": {"sha256": "b" * 64}, "images": {
            name: {"archive_sha256": hashlib.sha256(name.encode()).hexdigest(), "image_id": CONTENT[name]}
            for name in clean_account.SERVICES}}
        load = clean_account.script

        def script(name):
            module = load(name)
            if name == "candidate-evidence":
                module.verify_archives = lambda _folder: candidate
            elif name == "web_image":
                module.build = lambda _release, tag: self.world.tagged.__setitem__(tag, "web")
            elif name == "run-reports-ecs-task":
                module.migrate = self.world.migrate
                module.describe_service = lambda _cluster, _service: {"desiredCount": self.world.here["reports"]}
            return module

        def which(name):
            return name

        original = clean_account.Account.__init__

        def account(this, *args, **kwargs):
            original(this, *args, **kwargs)
            this.work = self.root / "work" / this.work.name

        for target, name, value in (
                (subprocess, "run", self.world.run), (clean_account.shutil, "which", which), (clean_account.time, "sleep", lambda _s: None),
                (clean_account.urllib.request, "urlopen", self.world.urlopen), (clean_account, "resolve", self.world.resolve),
                (clean_account, "script", script), (clean_account.Account, "__init__", account)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.dict(os.environ, {"HUELLAMAP_BACKUP_PASSPHRASE": "a long passphrase for tests"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_main(self, command, account, *args, environment="qa"):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = clean_account.main([command, "--environment", environment, "--account", account,
                                       *(() if command == "status" else ("--yes",)), *map(str, args)])
        self.output = output.getvalue()
        return code

    def up(self, account, *args, **kwargs):
        return self.run_main("up", account, "--host", "map.example.org", "--release", self.release, "--academy-lab-role", *args, **kwargs)

    def final(self, account, environment="qa"):
        return self.world.accounts[account]["state"][f"clean-platform/{environment}.tfstate"]

    def test_a_new_account_stops_at_dns_and_then_finishes(self):
        self.assertEqual(self.up(FIRST), 3)
        self.assertIn("_check.example.org", self.output)
        self.assertIn("CNAME  map.example.org  ->  balancer.example", self.output)
        self.assertNotIn("identity_ecs", self.final(FIRST))
        self.world.dns = True
        self.assertEqual(self.up(FIRST), 0)
        final = self.final(FIRST)
        self.assertEqual(final["reports_ecs_intermediary"]["desired_count"], 1)
        self.assertEqual(final["events"], dict.fromkeys(clean_account.EVENTS, False))
        first = [values["reports_ecs_intermediary"]["desired_count"] for values in self.world.applied if "reports_ecs_intermediary" in values]
        self.assertEqual(first, [0, 1], "Reports must not start before its migration")
        applied = len(self.world.applied)
        self.assertEqual(self.up(FIRST), 0)
        self.assertEqual(len(self.world.applied), applied, "a repeated run must not change anything")

    def test_every_interruption_can_be_resumed(self):
        self.world.dns = True
        backup = self.backup()
        for restore in ((), ("--restore", backup)):
            self.world.accounts.pop(FIRST, None)
            self.world.reset()
            self.world.calls, self.world.stop_at = 0, None
            self.assertEqual(self.up(FIRST, *restore), 0)
            expected, total = self.final(FIRST), self.world.calls
            for step in range(1, total + 1):
                self.world.accounts.pop(FIRST)
                self.world.reset()
                self.world.calls, self.world.stop_at = 0, step
                with self.subTest(step=step, restore=bool(restore)):
                    with self.assertRaises(Interrupted):
                        self.up(FIRST, *restore)
                    self.world.stop_at = None
                    self.assertEqual(self.up(FIRST, *restore), 0)
                    self.assertEqual(self.final(FIRST), expected)
                    self.assertNotIn(f"huellamap-restore-qa-{FIRST}", self.world.accounts[FIRST]["buckets"])
                    if restore:
                        self.assertEqual(self.world.accounts[FIRST]["parameters"]["/huellamap/qa/automation/N8N_ENCRYPTION_KEY"], self.key)

    def backup(self):
        """Backup of an installation in the second account."""
        self.world.active = SECOND
        self.assertEqual(self.up(SECOND), 0)
        here = self.world.accounts[SECOND]
        self.key = here["parameters"]["/huellamap/qa/automation/N8N_ENCRYPTION_KEY"]
        here["buckets"][f"huellamap-photos-qa-{SECOND}"]["reports/1/photo.jpg"] = (b"photo", "image/jpeg")
        folder = self.root / "backup"
        self.assertEqual(self.run_main("backup", SECOND, "--output", folder), 0)
        self.assertNotIn(f"huellamap-restore-qa-{SECOND}", here["buckets"])
        self.world.active = FIRST
        return folder

    def test_replacing_the_account_moves_the_data_and_nothing_else(self):
        self.world.dns = True
        backup = self.backup()
        self.assertEqual(json.loads((backup / "backup.json").read_text(encoding="utf-8"))["databases"]["search"], {"tables": 1, "rows": 2})
        for path in backup.rglob("*.gpg"):
            self.assertNotIn(self.key.encode(), path.read_bytes())
        self.assertNotIn(SECOND, (backup / "backup.json").read_text(encoding="utf-8"))
        before = json.dumps(self.world.accounts[SECOND]["state"], sort_keys=True)
        self.assertEqual(self.up(FIRST, "--restore", backup), 0)
        here = self.world.accounts[FIRST]
        self.assertEqual(here["buckets"][f"huellamap-photos-qa-{FIRST}"], {"reports/1/photo.jpg": (b"photo", "image/jpeg")})
        self.assertEqual([item["name"] for item in here["tasks"][0][1]], list(clean_account.DATABASES))
        self.assertEqual(here["tasks"][1][0], "database-backup", "the restored rows must be compared")
        self.assertEqual(json.dumps(self.world.accounts[SECOND]["state"], sort_keys=True), before)
        self.assertNotIn(SECOND, json.dumps(here["state"]))
        # The data is never restored twice.
        self.assertEqual(self.up(FIRST, "--restore", backup), 0)
        self.assertEqual(sum(bool(dumps) for name, dumps in here["tasks"] if name == "database"), 1)

    def test_a_damaged_or_foreign_backup_is_refused(self):
        self.world.dns = True
        backup = self.backup()
        (backup / "db/reports.dump.gpg").write_bytes(b"damaged")
        with self.assertRaisesRegex(SystemExit, "damaged"):
            self.up(FIRST, "--restore", backup)
        with self.assertRaisesRegex(SystemExit, "outside the repository"):
            self.run_main("backup", FIRST, "--output", ROOT / "backup") if self.up(FIRST) == 0 else None
        with self.assertRaisesRegex(SystemExit, "only restored in a new installation"):
            self.up(FIRST, "--restore", backup)

    def seal(self, account, **changes):
        """The workflows deployed and sealed newer images, and the progress file does not know it."""
        here = self.world.accounts[account]
        digests = {name: "sha256:" + hashlib.sha256(f"sealed {name}".encode()).hexdigest() for name in (*clean_account.SERVICES, "web")}
        rows = [{"name": name, "repository": f"huellamap/{name}", "digest": digest, "image_config_digest": CONTENT[name]}
                for name, digest in digests.items()]
        manifest = {"release_id": "qa-sealed", "environment": "qa", "validated": True, "source_commit": "c" * 40,
                    "deployment_target": {"account_id": account}, "services": rows[:2], "projections": rows[2:4],
                    "web": {**rows[4], "bundle_sha256": "b" * 64}, **changes}
        here["images"].update({(f"huellamap/{name}", "sealed"): digest for name, digest in digests.items()})
        here["parameters"]["/huellamap/qa/app/releases/active"] = "qa-sealed"
        here["parameters"]["/huellamap/qa/app/releases/qa-sealed"] = json.dumps(manifest)
        return digests

    def test_the_sealed_release_is_never_replaced_by_an_older_one(self):
        self.world.dns = True
        self.up(FIRST)
        digests = self.seal(FIRST)
        self.run_main("events", FIRST, "--set", "outbox=on")
        self.assertEqual(self.final(FIRST)["release_images"], digests)
        self.assertEqual(self.run_main("up", FIRST), 0)
        self.assertEqual(self.final(FIRST)["release_images"], digests)
        # The same content is accepted, but the sealed digests stay.
        self.up(FIRST)
        self.assertEqual(self.final(FIRST)["release_images"], digests)
        applied = len(self.world.applied)
        self.seal(FIRST, web={"name": "web", "repository": "huellamap/web", "digest": digests["web"], "bundle_sha256": "d" * 64})
        with self.assertRaisesRegex(SystemExit, "does not contain the sealed release"):
            self.up(FIRST)
        for changes in ({"validated": False}, {"deployment_target": {"account_id": SECOND}}, {"environment": "prod"}):
            self.seal(FIRST, **changes)
            with self.assertRaisesRegex(SystemExit, "not a validated release"):
                self.run_main("up", FIRST)
        self.seal(FIRST)
        self.world.accounts[FIRST]["images"].pop(("huellamap/web", "sealed"))
        with self.assertRaisesRegex(SystemExit, "web: the registry does not hold"):
            self.run_main("events", FIRST, "--set", "outbox=off")
        self.assertEqual(len(self.world.applied), applied)

    def test_a_backup_changes_no_service_and_has_a_durable_copy(self):
        self.world.dns = True
        self.up(FIRST)
        self.seal(FIRST)
        here = self.world.accounts[FIRST]
        applied, here["running"] = len(self.world.applied), ["task"]
        folder = self.root / "one"
        self.run_main("backup", FIRST, "--output", folder)
        self.assertEqual(len(self.world.applied), applied)
        self.assertEqual(here["power"], [], "a running database is not stopped")
        self.assertIn("WARNING: 2 service tasks", self.output)
        manifest = json.loads((folder / "backup.json").read_text(encoding="utf-8"))
        self.assertEqual((manifest["release"], manifest["quiesced"]), ("qa-sealed", False))
        copy = {key.split("/", 1)[1]: data for key, (data, _) in here["buckets"][f"huellamap-backups-qa-{FIRST}"].items()}
        self.assertEqual(copy, {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()})
        self.assertEqual({name for name in copy if name.startswith("tfstate/")}, {"tfstate/bootstrap__qa.json.gpg"})
        vault = clean_account.Vault(folder)
        self.assertEqual(vault.release()["release_id"], "qa-sealed")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(clean_account.main(["verify", "--input", str(folder)]), 0)
        (folder / "extra.gpg").write_bytes(b"x")
        with self.assertRaisesRegex(SystemExit, "does not list"):
            vault.verify()

    def test_a_parked_database_is_always_stopped_again(self):
        self.world.dns = True
        self.up(FIRST)
        here = self.world.accounts[FIRST]
        here["database"] = "stopped"
        with self.assertRaisesRegex(SystemExit, "--start-database"):
            self.run_main("backup", FIRST, "--output", self.root / "no")
        self.run_main("backup", FIRST, "--output", self.root / "one", "--start-database")
        self.assertEqual((here["power"], here["database"]), (["start-db-instance", "stop-db-instance"], "stopped"))
        for number, damage in enumerate(({"reports.dump": b"PGDMP changed"}, {"SHA256SUMS": b""})):
            self.world.damage = damage
            with self.assertRaisesRegex(SystemExit, "does not match its hashes"):
                self.run_main("backup", FIRST, "--output", self.root / f"bad{number}", "--start-database")
            self.assertEqual(here["database"], "stopped")
            self.assertFalse((self.root / f"bad{number}/backup.json").exists())
            self.assertNotIn(f"huellamap-restore-qa-{FIRST}", here["buckets"])

    def test_an_interrupted_backup_stops_the_database_in_the_next_run(self):
        self.world.dns = True
        self.up(FIRST)
        here = self.world.accounts[FIRST]
        here["database"] = "available"
        progress = here["buckets"][f"huellamap-tfstate-{FIRST}-us-east-1"]
        state = json.loads(progress["bootstrap/qa.json"][0])
        progress["bootstrap/qa.json"] = (json.dumps({**state, "database_started": True}).encode(), None)
        self.run_main("backup", FIRST, "--output", self.root / "one")
        self.assertEqual(here["database"], "stopped")

    def test_a_restore_with_different_rows_is_refused(self):
        self.world.dns = True
        backup = self.backup()
        vault = clean_account.Vault(backup)
        inventory = vault.inventory()
        inventory["reports"]["public.reports_table"][0] = 3
        vault.write("inventory.json", json.dumps(inventory).encode())
        details = json.loads((backup / "backup.json").read_text(encoding="utf-8"))
        vault.seal({key: value for key, value in details.items() if key != "files"})
        with self.assertRaisesRegex(SystemExit, "reports: public.reports_table"):
            self.up(FIRST, "--restore", backup)
        self.assertNotIn("data_host", self.final(FIRST))

    def test_the_backup_requires_its_sealed_release(self):
        self.world.dns, self.world.active = True, SECOND
        self.up(SECOND)
        self.seal(SECOND, web={"name": "web", "repository": "huellamap/web", "digest": CONTENT["web"], "bundle_sha256": "d" * 64})
        self.world.accounts[SECOND]["images"]["huellamap/web", "sealed"] = CONTENT["web"]
        self.run_main("backup", SECOND, "--output", self.root / "backup")
        self.world.active = FIRST
        with self.assertRaisesRegex(SystemExit, "does not contain the sealed release"):
            self.up(FIRST, "--restore", self.root / "backup")

    def test_dns_is_updated_without_manual_steps(self):
        self.world.accounts.clear()
        self.world.here["parameters"]["/huellamap/qa/dns/DYNV6_TOKEN"] = "dns-token"
        self.world.dns_records = {1: {"type": "CNAME", "name": "map", "data": "old.example."},
                                  2: {"type": "A", "name": "other", "data": "192.0.2.9"}}
        self.assertEqual(self.up(FIRST), 0)
        self.assertEqual(self.world.dns_records[1]["data"], "balancer.example.")
        self.assertEqual(self.world.dns_records[2]["data"], "192.0.2.9")
        self.assertEqual(self.world.dns_calls, [
            {"type": "CNAME", "name": "_check", "data": "_x.acm-validations.aws."}, {"data": "balancer.example."}])
        self.assertNotIn("dns-token", self.output)
        self.world.dns_records[1] = {"type": "A", "name": "map", "data": "192.0.2.9"}
        self.world.dns = False
        with self.assertRaisesRegex(SystemExit, "other records"):
            self.up(FIRST)

    def test_expired_credentials_and_another_account_are_different(self):
        self.world.valid = False
        with self.assertRaisesRegex(SystemExit, "expired"):
            self.up(FIRST)
        self.world.valid, self.world.active = True, SECOND
        with self.assertRaisesRegex(SystemExit, f"belong to account {SECOND}"):
            self.up(FIRST)
        self.assertEqual(self.world.accounts, {}) if not self.world.accounts else self.assertEqual(self.world.here["buckets"], {})

    def test_shared_roles_must_be_accepted(self):
        for environment in ("qa", "prod"):
            with self.assertRaisesRegex(SystemExit, "academy-lab-role"):
                self.run_main("up", FIRST, "--host", "map.example.org", "--release", self.release, environment=environment)

    def test_a_plan_that_deletes_data_is_not_applied(self):
        self.world.dns = True
        self.world.changes = [{"address": "aws_db_instance.this", "type": "aws_db_instance", "change": {"actions": ["delete", "create"]}}]
        with self.assertRaisesRegex(SystemExit, "aws_db_instance.this"):
            self.up(FIRST)
        self.assertEqual(self.world.applied, [])

    def test_events_are_explicit_and_survive_a_release(self):
        self.world.dns = True
        self.up(FIRST)
        with self.assertRaisesRegex(SystemExit, "need the outbox"):
            self.run_main("events", FIRST, "--set", "n8n=on")
        self.run_main("events", FIRST, "--set", "search_consumer=on", "--set", "outbox=on")
        self.up(FIRST)
        self.assertEqual([name for name, value in self.final(FIRST)["events"].items() if value], ["search_consumer", "outbox"])

    def test_qa_and_prod_only_differ_in_their_inputs(self):
        self.world.dns = True
        self.up(FIRST, environment="qa")
        self.world.active = SECOND
        self.up(SECOND, environment="prod")
        self.assertEqual(set(self.final(FIRST)), set(self.final(SECOND, "prod")))


@unittest.skipUnless(os.environ.get("CLEAN_ACCOUNT_TERRAFORM"), "needs an initialized clean-platform stack")
class GeneratedInputTest(unittest.TestCase):
    """Empty state, two accounts, both environments and every stage, against the real Terraform files."""

    def test_every_stage_in_two_accounts(self):
        for environment, account, known in (("qa", FIRST, True), ("prod", SECOND, True), ("qa", SECOND, False)):
            state = {"host": f"{environment}.example.org", "ami_id": "ami-0123456789abcdef0", "academy_lab_role": True, "groq": True,
                     "certificate_arn": f"arn:aws:acm:us-east-1:{account}:certificate/one", "images": CONTENT}
            header = (clean_account.STACK / "tests/qa.tftest.hcl").read_text(encoding="utf-8").split("\nvariables {")[0]
            text = header.replace("111111111111", account).replace("huellamap-qa", f"huellamap-{environment}").replace('defaults = { address = ', (
                'defaults = { master_user_secret = [{ secret_arn = "arn:aws:secretsmanager:us-east-1:%s:secret:admin", '
                'secret_status = "active", kms_key_id = "key" }], address = ') % account)
            if not known:
                # As in a new account: what AWS assigns is unknown while planning.
                text = text.replace("  override_during = plan\n", "")
            text = text.replace('  mock_resource "aws_security_group" {', (
                '  mock_resource "aws_ecr_repository" {\n    defaults = { repository_url = "%s.dkr.ecr.us-east-1.amazonaws.com/one" }\n  }\n\n'
                '  mock_resource "aws_security_group" {') % account)
            cases = [(stage, {}) for stage in clean_account.STAGES]
            cases += [("running", {"events": dict.fromkeys(clean_account.EVENTS, True)})]
            for number, (stage, extra) in enumerate(cases):
                values = clean_account.variables(SETTINGS, environment, account, {**state, **extra}, stage)
                text += f'\n\nrun "{stage}_{number}" {{\n  command = plan\n  variables {{\n'
                text += "".join(f"    {name} = {json.dumps(value)}\n" for name, value in values.items())
                text += ("  }\n  override_data {\n    target = data.aws_caller_identity.current\n"
                         f'    values = {{ account_id = "{account}" }}\n  }}\n')
                if "storage_broker" in values:
                    text += ("  override_resource {\n    target = module.storage_broker[0].aws_security_group.nlb\n"
                             '    values = { id = "sg-1123456789abcdef0" }\n' + ('    override_during = plan\n' if known else '') + '  }\n')
                    for index, name in enumerate(("primary", "secondary")):
                        subnet = {"vpc_id": "vpc-0123456789abcdef0", "availability_zone": f"us-east-1{'ab'[index]}",
                                  "cidr_block": values["private_subnet_cidrs"][index]}
                        text += (f'  override_data {{\n    target = module.storage_broker[0].data.aws_subnet.selected["{name}"]\n'
                                 f"    values = {json.dumps(subnet)}\n  }}\n")
                text += "}\n"
            with self.subTest(environment=environment, known=known):
                output = self.run_test(clean_account.STACK, text, len(cases))
                self.assertEqual(set(re.findall(r"\b[0-9]{12}\b", output)), {account}, "another account appears in the plan")
                if known:
                    self.check_container_order(text, len(cases))

    def run_test(self, stack, text, cases):
        with tempfile.TemporaryDirectory(dir=stack, prefix="generated-") as folder:
            Path(folder, "account.tftest.hcl").write_text(text, encoding="utf-8")
            result = subprocess.run(
                ["terraform", f"-chdir={stack}", "test", "-no-color", "-verbose", f"-test-directory={Path(folder).name}"],
                capture_output=True, text=True, encoding="utf-8",
                env={"TF_DATA_DIR": str(clean_account.STACK / ".terraform"), **os.environ})
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-4000:])
        self.assertIn(f"{cases} passed", result.stdout)
        return result.stdout

    def check_container_order(self, text, cases):
        """AWS returns the containers of a task in another order, so the tasks that reuse them must not depend on it."""
        conditions = {
            "database_backup": (("foundation", "data", "identity", "services", "running"), """
      [for item in jsondecode(aws_ecs_task_definition.database_backup["task"].container_definitions) : item.name] == ["fetch", "dump", "upload"] &&
      sort([for item in jsondecode(aws_ecs_task_definition.database_backup["task"].container_definitions)[1].secrets : item.name]) == tolist(["PGPASSWORD", "PGUSER"])"""),
            "realm": (("identity", "services", "running"), """
      jsondecode(aws_ecs_task_definition.realm["live"].container_definitions)[0].name == "rds-ca" &&
      contains([for item in jsondecode(aws_ecs_task_definition.realm["live"].container_definitions)[1].secrets : item.name], "KC_DB_PASSWORD")"""),
        }
        for stages, condition in conditions.values():
            for stage in stages:
                text = re.sub(rf'(\nrun "{stage}_\d+" {{\n)', lambda found: (
                    f"{found[1]}  assert {{\n    condition = ({condition}\n    )\n"
                    '    error_message = "The task reuses the wrong container."\n  }\n'), text)
        with tempfile.TemporaryDirectory(dir=clean_account.STACK.parent, prefix="generated-") as folder:
            stack = Path(folder, "..").resolve() / Path(folder).name
            shutil.copytree(clean_account.STACK, stack, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".terraform", "tests", "generated-*"))
            for name, resource in (("database.tf", '"aws_ecs_task_definition" "database_bootstrap"'),
                                   ("identity.tf", '"aws_ecs_task_definition" "qa_identity"')):
                before, task = (stack / name).read_text(encoding="utf-8").split(f"resource {resource}", 1)
                changed = task.replace("jsonencode([", "jsonencode(reverse([", 1).replace("\n  ])\n", "\n  ]))\n", 1)
                self.assertNotEqual(changed, task)
                (stack / name).write_text(f"{before}resource {resource}{changed}", encoding="utf-8")
            self.run_test(stack, text, cases)


if __name__ == "__main__":
    unittest.main()
