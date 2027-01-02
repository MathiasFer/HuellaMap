"""Offline tests for scripts/clean_account.py: several simulated accounts, empty state and interrupted runs.

The second class checks the generated Terraform input with a mocked provider. It needs an initialized clean-platform
stack and only runs with CLEAN_ACCOUNT_TERRAFORM=1.
"""
import base64
import contextlib
import copy
import datetime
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
import threading
import time
import unittest
from unittest.mock import patch
import urllib.parse

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import clean_account  # noqa: E402
import disposable  # noqa: E402

PERSISTENT = {"vpc_id": "vpc-1", "public_subnet_ids": ["subnet-1", "subnet-2"], "private_subnet_ids": ["subnet-3", "subnet-4"],
              "ecr_repository_urls": {"web": "registry/huellamap/web"}, "data_volume_id": "vol-1"}
CREATED = "2026-01-01T00:00:00+00:00"
DATABASE = "module.postgres_rds[0].aws_db_instance.this"


def change(address, *actions, before=None, after=None):
    kind = re.sub(r"\[[^]]*\]", "", address).split(".")[-2]
    return {"address": address, "type": kind, "mode": "managed", "change": {"actions": list(actions), "before": before, "after": after}}


FIRST, SECOND = "123456789012", "210987654321"
SETTINGS = json.loads(clean_account.SETTINGS.read_text(encoding="utf-8"))
CONTENT = {name: "sha256:" + hashlib.sha256(name.encode()).hexdigest() for name in (*clean_account.SERVICES, "web", "storage-renewer")}
EXTENDED = {f"{name}-service": "sha256:" + hashlib.sha256(name.encode()).hexdigest() for name in clean_account.INTEGRATION}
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
        self.backup_versions, self.composite_backups = {}, set()
        self.ignored, self.gate = {}, []
        self.counting, self.answers, self.asked, self.downloads = threading.Lock(), {}, [], {}
        self.active, self.accounts, self.valid, self.dns = FIRST, {}, True, False
        self.calls, self.stop_at, self.tagged, self.applied = 0, None, {}, []
        self.damage, self.dns_records, self.dns_calls, self.dns_cuts = None, {}, [], []
        self.dns_zones = [{"id": 7, "name": "example.org"}]
        self.workflows = {**dict.fromkeys(disposable.GATES, "active"), **dict.fromkeys(disposable.INCOMPATIBLE, "disabled_manually")}
        self.qa_code = "old code"
        self.deployments, self.destroyed, self.extra_deletions, self.failed_destroys = [], 0, [], 0
        self.reset()

    def reset(self):
        self.local_backend = {}

    @property
    def here(self):
        return self.accounts.setdefault(self.active, {
            "buckets": {}, "parameters": {}, "images": {}, "state": {}, "tasks": [], "login": False, "reports": None,
            "database": "available", "snapshots": [], "power": [], "running": [], "stopping": 0, "drain": 0, "hosts": {}, "hosts_made": 0})

    def run(self, command, input=None, **options):
        with self.counting:
            self.calls += 1
            if self.calls == self.stop_at:
                raise Interrupted
        command = [str(part) for part in command]
        output, code = getattr(self, command[0])(command[1:], input, options)
        if options.get("text") and isinstance(output, bytes):
            output = output.decode()
        result = subprocess.CompletedProcess(command, code, output, "" if options.get("text") else (self.error if code and not self.valid else b""))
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
            here["images"][repository, tag] = {**CONTENT, **EXTENDED}[self.tagged[arguments[-1]]]
        return b"", 0

    def git(self, _arguments, _data, _options):
        return b"git@github.com:owner/repository.git\n", 0

    def gh(self, arguments, _data, _options):
        if arguments[2].startswith("repos/owner/repository/actions/workflows?"):
            return "".join(f".github/workflows/{name}\t{state}\n" for name, state in self.workflows.items()).encode(), 0
        if "/contents/" in arguments[-1]:
            assert arguments[-1].endswith("?ref=qa")
            return self.qa_code.encode(), 0
        assert "repos/owner/repository/actions/runs?status=" in arguments[2]
        return "".join("\t".join(row) + "\n" for row in self.deployments if "waiting" in arguments[2]).encode(), 0

    def host(self, name, state="running"):
        here = self.here
        here["hosts_made"] += 1
        here["hosts"][name] = {"InstanceId": f"i-{here['hosts_made']}", "State": {"Name": state}, "LaunchTime": CREATED,
                               "BlockDeviceMappings": [{"Ebs": {"AttachTime": CREATED}}]}
        return here["hosts"][name]["InstanceId"]

    def terraform(self, arguments, _data, options):
        folder = options["env"]["TF_DATA_DIR"]
        operation, rest = arguments[1], arguments[2:]
        option = {part.split("=", 1)[0]: part.split("=", 1)[1] for part in rest if "=" in part}
        here = self.here
        if operation == "init":
            backend = dict(re.findall(r'^(\w+) = (.+)$', Path(option["-backend-config"]).read_text(), re.M))
            assert json.loads(backend["allowed_account_ids"]) == [self.active] and self.active in backend["bucket"]
            assert json.loads(backend["bucket"]) in here["buckets"]
            self.local_backend[folder] = json.loads(backend["key"])
            return b"", 0
        if operation == "state" and rest[0] == "mv":
            source, target = (Path(option[name]) for name in ("-state", "-state-out"))
            old = json.loads(source.read_bytes())
            new = json.loads(target.read_bytes()) if target.is_file() else {"resources": []}
            inside = [row for row in old["resources"] if ".".join(filter(None, (row.get("module"), row["type"], row["name"]))) == rest[-2]
                      or row.get("module") == rest[-2]]
            old["resources"] = [row for row in old["resources"] if row not in inside]
            for row in inside:
                if row["type"] == "aws_ebs_volume":
                    row.pop("module")
                    row["name"] = "data"
            new["resources"] += inside
            source.write_text(json.dumps(old), encoding="utf-8")
            target.write_text(json.dumps(new), encoding="utf-8")
            return b"", 0
        key = self.local_backend[folder]
        current = here["state"].get(key, {})
        if operation == "state":
            if rest[0] == "pull":
                if current and "resources" not in current and not key.startswith("clean-persistent/"):
                    current = {**current, "resources": [{"mode": "managed", "type": "aws_cloudwatch_log_group", "name": "one", "instances": [
                        {"attributes": {"id": name, "name": name}} for name in ("/ecs/huellamap-qa-identity", "/ecs/already-gone")]}]}
                return json.dumps(current).encode() if current else b"", 0
            assert rest[0] == "push"
            here["state"][key] = json.loads(Path(rest[-1]).read_bytes())
            return b"", 0
        persistent = key.startswith("clean-persistent/")
        locks = here["buckets"][f"huellamap-tfstate-{self.active}-us-east-1"]
        if operation == "force-unlock":
            assert json.loads(locks.pop(f"{key}.tflock")[0])["ID"] == rest[-1]
            return b"", 0
        assert f"{key}.tflock" not in locks, "Terraform would wait for this lock"
        if operation == "plan":
            wanted = json.loads(Path(option["-var-file"]).read_text(encoding="utf-8"))
            assert wanted["expected_account_id"] == self.active
            kind = "destroy" if "-destroy" in rest else "target" if "-target" in option else "apply"
            if persistent:
                assert kind == "apply", "the persistent resources are never destroyed"
            elif kind == "apply" and "resources" not in current:
                for level in LEVELS[:3]:
                    assert level in wanted or level not in current, f"{level} would be deleted"
                assert wanted["database_restore_storage"] is False
                assert wanted["persistent"] == (PERSISTENT if wanted["environment"] == "qa" else None)
            if kind == "target":
                # As ignore_changes: the snapshot of an existing instance never changes.
                database = {name: value for name, value in wanted["postgres_rds"].items() if name != "snapshot_identifier"}
                database |= {name: value for name, value in current["postgres_rds"].items() if name == "snapshot_identifier"}
                wanted = {**current, "postgres_rds": database}
            Path(option["-out"]).write_text(json.dumps({"kind": kind, "values": wanted, "key": key}), encoding="utf-8")
            return b"", 2 if (current if kind == "destroy" else wanted != current) else 0
        if operation == "show":
            saved = json.loads(Path(rest[-1]).read_text(encoding="utf-8"))
            rows = self.changes
            if saved["kind"] == "destroy":
                rows = [change("aws_ecs_service.one", "delete"), change(DATABASE, "delete"), *self.extra_deletions]
            elif saved["kind"] == "target":
                assert here["database"] == "available", "a stopped instance cannot be changed"
                rows = [change(DATABASE, "update", before=current["postgres_rds"], after=saved["values"]["postgres_rds"])]
            elif persistent:
                rows = self.persistent_changes
            return json.dumps({"resource_changes": rows, "planned_values": {"outputs": {"persistent": {"value": PERSISTENT}}}}).encode(), 0
        if operation == "apply":
            saved = json.loads(Path(rest[-1]).read_text(encoding="utf-8"))
            wanted = saved["values"]
            assert saved["key"] == key and ".rehearsal" not in key
            if saved["kind"] == "destroy":
                assert here["database"] is None or current["postgres_rds"]["deletion_protection"] is False
                assert not here["running"] and here["snapshots"], "destroyed without a backup"
                if self.failed_destroys:
                    self.failed_destroys -= 1
                    here["database"] = None
                    return b"", 1
                self.destroyed += 1
                here.update(database=None, hosts={}, reports=None)
                here["state"][key] = {}
                return b"", 0
            here["state"][key] = {**current, "applied": wanted} if persistent and "resources" in current else wanted
            if persistent:
                return b"", 0
            self.applied.append(wanted)
            if here["database"] is None:
                here["database"], here["restored_from"] = "available", wanted["postgres_rds"].get("snapshot_identifier")
            prefix = f"/huellamap/{wanted['environment']}/"
            if "data_host" in wanted and "data" not in here["hosts"]:
                here["parameters"][prefix + clean_account.HOST_READY] = self.host("data")
            if "storage_broker" in wanted:
                for role in ("primary", "secondary"):
                    if f"storage-broker-{role}" not in here["hosts"]:
                        self.host(f"storage-broker-{role}")
            published = (clean_account.DATA_PARAMETERS if "data_host" in wanted else ()) + (
                clean_account.BROKER_PARAMETERS if "storage_broker" in wanted else ())
            if "messaging_role_arn" in wanted.get("data_host", {}):
                published += tuple(name for name in clean_account.integration_parameters({"integration": dict.fromkeys(clean_account.INTEGRATION, True)}))
            for name in published:
                here["parameters"].setdefault(prefix + name, "published by the host")
            if "reports_ecs_intermediary" in wanted:
                here["reports"] = wanted["reports_ecs_intermediary"]["desired_count"]
                here["reports_image"] = wanted["release_images"]["reports-service"]
            return b"", 0
        assert operation == "output"
        task = {"account": self.active, "region": "us-east-1", "cluster": "jobs", "subnets": ["subnet-1"], "security_group": "sg-1"}
        arn = f"arn:aws:ecs:us-east-1:{self.active}:task-definition/"
        certificate = {
            "certificate_arn": f"arn:aws:acm:us-east-1:{self.active}:certificate/one",
            "certificate_dns_records": [{"type": "CNAME", "name": "_check.example.org", "value": "_x.acm-validations.aws"}]}
        values = {"persistent": PERSISTENT, **certificate} if persistent else {
            "database_bootstrap": {**task, "task_definition": arn + "database:1", "backup_task": arn + "database-backup:1",
                                   "transfer_bucket": None},
            "realm_task": {**task, "task_definition": arn + "realm:1"},
            "data_host": {"instance_id": here["hosts"].get("data", {}).get("InstanceId")},
            "postgres_rds_address": "database.example.us-east-1.rds.amazonaws.com",
            "gateway_public_alb_dns_name": "balancer.example",
            **(certificate if current.get("persistent") is None else {"certificate_arn": None, "certificate_dns_records": []})}
        return json.dumps({name: {"value": value} for name, value in values.items()}).encode(), 0

    persistent_changes = [change("terraform_data.protected", "create")]
    changes = [{"address": "aws_ecs_service.one", "type": "aws_ecs_service", "change": {"actions": ["update"]}}]

    def aws(self, arguments, data, _options):
        if self.calls >= self.expires_at:
            self.valid = False
        if not self.valid:
            return b"", 255
        while arguments[0].startswith("--"):
            arguments = arguments[2:]
        here, buckets = self.here, self.here["buckets"]
        operation, rest = arguments[1], arguments[2:]
        option = {rest[i]: rest[i + 1] for i in range(len(rest) - 1) if rest[i].startswith("--")}
        answer, code = {}, 0
        bucket = option.get("--bucket")
        if operation in self.ignored:
            # AWS accepts the request, or refuses it, and nothing changes.
            self.ignored[operation] -= 1
            if not self.ignored[operation]:
                self.ignored.pop(operation)
        elif operation == "get-caller-identity":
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
            answer = {"Versions": [{"Key": key, "VersionId": self.backup_versions.get(key, "v1") or "null", "IsLatest": True,
                                    "ETag": hashlib.md5(contents).hexdigest()}
                                   for key, (contents, *_) in buckets[bucket].items() if key.startswith(option.get("--prefix", ""))]}
        elif operation == "describe-db-instances":
            answer = {"DBInstances": [{"DBInstanceIdentifier": "huellamap-qa-postgres", "DBInstanceStatus": here["database"]}]
                      if here["database"] else []}
        elif operation == "put-object":
            if option["--key"] in buckets[bucket]:
                return b"", 254
            buckets[bucket][option["--key"]] = (Path(option["--body"]).read_bytes(), None)
        elif operation == "delete-object":
            buckets[bucket].pop(option["--key"], None)
        elif operation == "describe-log-groups":
            answer = {"logGroups": [{"logGroupName": "/ecs/huellamap-qa-identity"}, {"logGroupName": "/ecs/huellamap-qa-identity-2"}]
                      if option["--log-group-name-prefix"] == "/ecs/huellamap-qa-identity" else []}
        elif operation == "filter-log-events":
            assert not here["running"], "the last lines of the services would be lost"
            answer = {"events": [{"message": "last line"}]}
        elif operation == "describe-load-balancers":
            answer = {"LoadBalancers": [{"LoadBalancerName": name, "LoadBalancerArn": name} for name in self.balancers]}
        elif operation == "delete-load-balancer":
            self.balancers = tuple(name for name in self.balancers if name != option["--load-balancer-arn"])
        elif operation == "describe-instances":
            name = json.loads(option["--filters"])[0]["Values"][0].split("-", 2)[2]
            answer = {"Reservations": [{"Instances": [here["hosts"][name]]}] if name in here["hosts"] else []}
        elif operation in ("stop-instances", "start-instances"):
            host = next(host for host in here["hosts"].values() if host["InstanceId"] == option["--instance-ids"])
            host["State"]["Name"] = "stopped" if operation.startswith("stop") else "running"
            if operation.startswith("start"):
                host["LaunchTime"] = clean_account.now().isoformat()
        elif operation == "describe-clusters":
            answer = {"clusters": [{"clusterName": name, "status": "ACTIVE"} for name in rest[rest.index("--clusters") + 1:]]
                      if here["reports"] is not None else [],
                      "failures": [{"arn": name, "reason": "MISSING"} for name in rest[rest.index("--clusters") + 1:]]
                      if here["reports"] is None else []}
        elif operation == "list-services":
            answer = {"serviceArns": ["huellamap-qa-identity"] if here["reports"] is not None else []}
        elif operation == "update-service":
            assert option["--desired-count"] == "0"
            # As in ECS: the desired status changes at once, and the containers work until their load balancer drains.
            here["running"], here["reports"], here["stopping"] = [], 0, here["drain"]
        elif operation == "describe-services":
            names = rest[rest.index("--services") + 1:]
            answer = {"services": [{"serviceName": name, "taskDefinition": name, "desiredCount": here["reports"],
                                    "runningCount": len(here["running"]), "pendingCount": 0} for name in names]}
        elif operation == "describe-task-definition":
            name = {"reports": "reports"}.get(option["--task-definition"], option["--task-definition"].rsplit("-", 1)[-1])
            images = here["state"][clean_account.platform_key(self.environment, self.environment == "qa")]["release_images"]
            image = self.wrong_image or images["web" if name == "web" else f"{name}-service"]
            answer = {"taskDefinition": {"containerDefinitions": [{"name": "storage-credentials", "image": "x"}, {"name": name, "image": f"registry/{name}@{image}"}]}}
        elif operation in ("start-db-instance", "stop-db-instance"):
            here["power"].append(operation)
            here["database"] = "available" if operation.startswith("start") else "stopped"
        elif operation == "describe-volumes":
            answer = {"Volumes": [{"VolumeId": "vol-1"}]}
        elif operation == "create-db-snapshot":
            assert here["database"] == "available"
            assert not here["stopping"], "a service that is still stopping could write between the snapshot and the dumps"
            here["snapshots"].append(option["--db-snapshot-identifier"])
        elif operation == "create-snapshot":
            here["snapshots"].append("snap-1")
            answer = {"SnapshotId": "snap-1"}
        elif operation == "describe-db-snapshots":
            answer = {"DBSnapshots": [{"Status": self.snapshot_status, "Encrypted": True}]}
        elif operation == "describe-snapshots":
            answer = {"Snapshots": [{"State": "completed", "Encrypted": True}]}
        elif operation == "get-parameters-by-path":
            answer = {"Parameters": [{"Name": name, "Type": "SecureString", "Value": value, "Version": 1}
                                     for name, value in here["parameters"].items() if name.startswith(option["--path"])]}
        elif operation == "head-object" and self.answers.get(option["--key"]):
            # What AWS answers to the next requests of this object, in place of the truth.
            self.asked.append(option["--key"])
            return self.answers[option["--key"]].pop(0)
        elif operation in ("head-object", "get-object"):
            self.asked.append(option["--key"])
            entry = buckets[bucket].get(option["--key"])
            if entry is None:
                return b"Backup object missing", 1
            contents, content_type = entry
            answer = {"ContentType": content_type}
            if "--checksum-mode" in rest:
                if (version := self.backup_versions.get(option["--key"], "v1")) is not None:
                    answer["VersionId"] = version
                if option["--key"] not in self.composite_backups:
                    answer.update(ChecksumType="FULL_OBJECT",
                                  ChecksumSHA256=base64.b64encode(hashlib.sha256(contents).digest()).decode())
            if operation == "get-object":
                Path(rest[-1]).write_bytes(contents)
        elif operation == "get-public-access-block":
            answer = {"PublicAccessBlockConfiguration": dict.fromkeys("abcd", True)}
        elif operation == "get-bucket-encryption":
            answer = {"ServerSideEncryptionConfiguration": {"Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms"}}]}}
        elif arguments[0] == "s3" and operation == "cp":
            source, target = rest[0], rest[1]
            if "--recursive" in rest and source.startswith("s3://"):
                name, key = source[5:].split("/", 1)
                for found, (contents, _kind) in list(buckets[name].items()):
                    if found.startswith(f"{key}/"):
                        self.asked.append(found)
                        # What arrives in place of the truth: other contents, nothing (None), or a failure after a part of the files.
                        contents = self.downloads.get(found, contents)
                        if callable(contents):
                            return contents()
                        if contents is None:
                            continue
                        path = Path(target) / found.removeprefix(f"{key}/")
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(contents)
                return b"", 0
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
            name, _, key = rest[0][5:].partition("/")
            if key:
                here["state"].pop(key, None)
            else:
                buckets[name].clear()
            return b"", 0
        elif operation == "presign":
            return f"https://s3.example/{rest[0][5:]}?X-Amz-Signature=x".encode(), 0
        elif operation == "describe-parameters":
            wanted = json.loads(option["--parameter-filters"])[0]["Values"]
            answer = {"Parameters": [{"Name": name, "Type": "SecureString", "LastModifiedDate": "2026-01-01T00:01:00+00:00"} for name in wanted if name in here["parameters"]]}
        elif operation == "put-parameter":
            if "--overwrite" in arguments:
                assert option["--name"].endswith(clean_account.DATABASE_HOST)
                here["parameters"][option["--name"]] = option["--value"]
                self.gate.append((option["--value"], "data" in here["hosts"]))
                return b"{}", 0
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
            cluster, wanted = option["--cluster"], option.get("--desired-status")
            stopped = ["old"] + (["draining"] if here["stopping"] else [])
            answer = {"taskArns": [] if cluster.endswith("bootstrap") else {"RUNNING": here["running"], "STOPPED": stopped}.get(wanted, [])}
        elif operation == "run-task":
            request = json.loads(option["--cli-input-json"])
            name = request["taskDefinition"].rsplit("/", 1)[1].split(":")[0]
            overrides = request["overrides"]["containerOverrides"]
            values = {item["name"]: item["value"] for entry in overrides for item in entry.get("environment", [])}
            here["commands"] = [entry["command"][0] for entry in overrides if "command" in entry]
            assert len(json.dumps(request["overrides"])) < 8192, "ECS refuses longer overrides"
            here["tasks"].append((name, json.loads(values.get("RESTORE_DUMPS", "[]"))))
            if values.get("DUMP") == "1":
                assert not here["stopping"], "a service that is still stopping could write during the dumps"
                here["quiet"] = values["QUIET"], len(here["snapshots"])
            if "UPLOAD" in values:
                assert len(option["--cli-input-json"]) < 8192 and here["database"] == "available"
                parts = urllib.parse.urlsplit(values["UPLOAD"])
                buckets[parts.netloc.split(".")[0]][parts.path[1:]] = (
                    archive(values["DATABASES"].split(), values["DUMP"] == "1", self.damage), None)
            answer = {"tasks": [{"taskArn": name}], "failures": []}
        elif operation == "describe-tasks":
            names = ("fetch", "bootstrap", "dump", "upload", "rds-ca", "reconcile")
            answer = {"tasks": [{"taskArn": task, "lastStatus": "RUNNING" if task in here["running"] else "DEACTIVATING" if task == "draining" and here["stopping"] else "STOPPED",
                                 "containers": [{"name": name, "exitCode": 0} for name in names]}
                                for task in rest[rest.index("--tasks") + 1:]]}
            here["stopping"] = max(0, here["stopping"] - 1)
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
        elif parts.path in ("/api/analytics/reports/summary", "/api/organizations/mine"):
            raise clean_account.urllib.error.HTTPError(address, 401, "", {}, io.BytesIO())
        elif parts.path == "/api/map/density" and not {"west", "south", "east", "north", "zoom"} <= set(urllib.parse.parse_qs(parts.query)):
            # As the real service: without its viewport the answer is 400.
            raise clean_account.urllib.error.HTTPError(address, 400, "", {}, io.BytesIO())
        response = io.BytesIO(body)
        response.status = status
        return response

    def dynv6(self, request, path):
        assert request.headers["Authorization"] == "Bearer dns-token"
        method = request.get_method()
        body = json.loads(request.data) if request.data else None
        if path.startswith("/zones/by-name/"):
            # As the real service with a name that is not a zone.
            raise TimeoutError
        cut = self.dns_cuts.pop(0) if self.dns_cuts else None
        if cut == "before":
            raise TimeoutError
        if path == "/zones":
            answer = self.dns_zones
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
        if cut == "after":
            # The change arrived, and its answer did not.
            raise TimeoutError
        response = io.BytesIO(json.dumps(answer).encode())
        response.status = 200
        return response

    error, expires_at = b"An error occurred (ExpiredToken) when calling an operation", float("inf")
    environment, wrong_image, snapshot_status, balancers = "qa", None, "available", ("another-project",)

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
        candidate = self.candidate = {"head_sha": "a" * 40, "frontend": {"sha256": "b" * 64}, "images": {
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
            elif name == "deployment_target":
                module.load = lambda _environment: {"account_id": FIRST}
            return module

        def which(name):
            return name

        original = clean_account.Account.__init__

        def account(this, *args, **kwargs):
            original(this, *args, **kwargs)
            this.work = self.root / "work" / this.work.name
            if self.new_session:
                this.work.mkdir(parents=True, exist_ok=True)
                (this.work / "session.json").write_text(json.dumps({"reserve": 10, "recorded": now().isoformat(), "ends": (
                    now() + datetime.timedelta(minutes=239)).isoformat()}))

        # Every reading of the clock is one second later, so two backups never have the same name.
        self.clock, self.new_session = datetime.datetime(2026, 1, 2, tzinfo=datetime.timezone.utc), True

        def now():
            self.clock += datetime.timedelta(seconds=1)
            return self.clock

        for target, name, value in (
                (clean_account, "now", now),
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
        output, self.world.environment = io.StringIO(), environment
        with contextlib.redirect_stdout(output):
            try:
                code = clean_account.main([command, "--environment", environment, "--account", account,
                                           "--yes", *map(str, args)])
            except BaseException:
                self.failed_output = output.getvalue()
                raise
        self.output = output.getvalue()
        return code

    def up(self, account, *args, **kwargs):
        return self.run_main("up", account, "--host", "map.example.org", "--release", self.release, "--academy-lab-role", *args, **kwargs)

    def final(self, account, environment="qa"):
        return self.world.accounts[account]["state"][clean_account.platform_key(environment, environment == "qa")]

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
                    self.unlock()
                    self.assertEqual(self.up(FIRST, *restore), 0)
                    self.assertEqual(self.final(FIRST), expected)
                    self.assertNotIn(f"huellamap-restore-qa-{FIRST}", self.world.accounts[FIRST]["buckets"])
                    if restore:
                        self.assertEqual(self.world.accounts[FIRST]["parameters"]["/huellamap/qa/automation/N8N_ENCRYPTION_KEY"], self.key)

    def unlock(self):
        """Only needed when the computer stopped exactly while it released the lock."""
        buckets = self.world.here["buckets"]
        if "bootstrap/qa.lock" in buckets.get(f"huellamap-tfstate-{FIRST}-us-east-1", {}):
            self.run_main("unlock", FIRST)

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
        with self.assertRaisesRegex(SystemExit, "Shutdown is unconfirmed"):
            self.run_main("backup", FIRST, "--output", folder)
        self.assertFalse(folder.exists())
        here["running"] = []
        self.run_main("backup", FIRST, "--output", folder)
        self.assertEqual(len(self.world.applied), applied)
        self.assertEqual(here["power"], [], "a running database is not stopped")
        manifest = json.loads((folder / "backup.json").read_text(encoding="utf-8"))
        self.assertEqual((manifest["release"], manifest["quiesced"]), ("qa-sealed", True))
        stored = {key.split("/", 1)[1]: data for key, (data, _) in here["buckets"][f"huellamap-backups-qa-{FIRST}"].items()}
        self.assertEqual(stored, {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()})
        self.assertEqual({name for name in stored if name.startswith("tfstate/")}, {
            "tfstate/bootstrap__qa.json.gpg", "tfstate/clean-platform__qa.tfstate.gpg"}, "the second one is the closed path")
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
        self.assertEqual(self.world.gate[-1], ("pending", False), "the data host never received the address")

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

    def test_the_dns_zone_is_the_longest_parent_of_the_token(self):
        dynv6, zones = clean_account.script("dynv6"), [{"id": 1, "name": "example.org"}, {"id": 2, "name": "qa.example.org"}]
        self.world.dns_zones = zones
        self.assertEqual(dynv6.zone_of("dns-token", "map.qa.example.org")["id"], 2)
        self.assertEqual(dynv6.zone_of("dns-token", "map.example.org")["id"], 1)
        for others in ([], [{"id": 3, "name": "other.org"}, {"id": 4, "name": "ple.org"}, {"id": 5, "name": "org"}]):
            self.world.dns_zones = others
            with self.assertRaisesRegex(SystemExit, "cannot edit the zone"):
                dynv6.publish("dns-token", {"map.example.org": "balancer.example"})
        self.assertEqual(self.world.dns_calls, [], "nothing is written in a zone that is not its own")

    def test_a_short_cut_of_the_dns_provider_does_not_stop_the_reconstruction(self):
        dynv6, records = clean_account.script("dynv6"), {"map.example.org": "balancer.example"}
        self.world.dns_zones = [{"id": 1, "name": "example.org"}]
        # Each request can be lost: the zones, the records, and the change before or after it arrives.
        for cuts in (["before"], [None, "before"], [None, None, "before"], [None, None, "after"], ["before"] * 3):
            with self.subTest(cuts=cuts):
                self.world.dns_records.clear()
                self.world.dns_calls.clear()
                self.world.dns_cuts = list(cuts)
                dynv6.publish("dns-token", records)
                self.assertEqual(len(self.world.dns_calls), 1, "the change is sent once")
                self.assertEqual([row["data"] for row in self.world.dns_records.values()], ["balancer.example."])
        # A long cut still stops, and an answer that refuses is never repeated.
        self.world.dns_records.clear()
        self.world.dns_cuts = ["before"] * 10
        with self.assertRaisesRegex(SystemExit, "not reachable"):
            dynv6.publish("dns-token", records)
        self.assertEqual(len(self.world.dns_cuts), 10 - dynv6.ATTEMPTS)
        self.world.dns_cuts, self.world.dns_records[1] = [], {"type": "A", "name": "map", "data": "192.0.2.9"}
        with patch.object(dynv6, "publish_once", side_effect=dynv6.publish_once) as once, self.assertRaisesRegex(SystemExit, "other records"):
            dynv6.publish("dns-token", records)
        self.assertEqual(once.call_count, 1)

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


class TaskDefinitionTest(unittest.TestCase):
    def test_no_task_reads_what_aws_returns_for_another(self):
        """AWS adds fields to a task when it creates it, and the plan of a task that copies them stops being valid during the apply."""
        files = {path.name: path.read_text(encoding="utf-8") for path in clean_account.STACK.glob("*.tf")}
        for name, text in files.items():
            self.assertNotRegex(text, r"aws_ecs_task_definition\.[^\n]*\.container_definitions", name)
        self.assertIn("lookup(local.identity_containers,", files["realm.tf"])
        self.assertIn("lookup(local.database_containers,", files["database-backup.tf"])


class DisposableTest(CleanAccountTest):
    """Teardown and reconstruction of QA."""

    def setUp(self):
        super().setUp()
        self.world.dns = True
        patcher = patch.object(clean_account, "rehearse", lambda vault: self.rehearsed.append(vault.folder))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.rehearsed = []

    def install(self):
        self.up(FIRST)
        self.digests = self.seal(FIRST)
        self.run_main("up", FIRST)
        self.run_main("events", FIRST, "--set", "outbox=on")
        self.here = self.world.accounts[FIRST]

    def progress(self):
        return json.loads(self.here["buckets"][f"huellamap-tfstate-{FIRST}-us-east-1"]["bootstrap/qa.json"][0])

    def down(self):
        return self.run_main("down", FIRST, "--output", self.root / "backups")

    def test_a_complete_cycle_keeps_the_data_and_the_release(self):
        self.install()
        before, here = self.final(FIRST), self.here
        persistent = here["state"]["clean-persistent/qa.tfstate"]
        self.run_main("ready", FIRST)
        self.assertEqual(self.down(), 0)
        self.assertEqual((here["database"], here["hosts"], self.final(FIRST)), (None, {}, {}))
        self.assertEqual(len(self.rehearsed), 1, "the backup is restored locally before destroying anything")
        self.assertIn("Persistent resources verified", self.output)
        with self.assertRaisesRegex(SystemExit, "not running"):
            self.run_main("ready", FIRST)
        with self.assertRaisesRegex(SystemExit, "environment is down"):
            self.run_main("backup", FIRST, "--output", self.root / "other")
        self.assertEqual(self.down(), 0)
        self.assertEqual(self.world.destroyed, 1, "a second teardown does nothing")

        # What the teardown erased is still readable, on this computer and in S3.
        folder = next((self.root / "backups").glob("evidence-*"))
        evidence = clean_account.Vault(folder)
        self.assertEqual(json.loads(evidence.read("logs/ecs__huellamap-qa-identity.json")), [{"message": "last line"}])
        self.assertEqual(json.loads(evidence.read("ecs/huellamap-qa-reports.json"))["services"][0]["serviceName"], "huellamap-qa-identity")
        self.assertIn(DATABASE, json.loads(evidence.read("destroy-plan.json")))
        self.assertEqual(json.loads((folder / "evidence.json").read_text())["log_events"], {"/ecs/huellamap-qa-identity": 1})
        self.assertEqual({key.split("/", 2)[2] for key in here["buckets"][f"huellamap-backups-qa-{FIRST}"] if key.startswith("evidence/")},
                         {path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()})

        tasks, pushed = len(here["tasks"]), dict(here["images"])
        real, stops = clean_account.Account.realm, [True]

        def interrupted(account):
            if stops.pop() if stops else False:
                account.state["attempt"]["began"] = (clean_account.now() - datetime.timedelta(minutes=40)).isoformat()
                account.save()
                raise SystemExit("terraform apply failed")
            return real(account)
        with patch.object(clean_account.Account, "realm", interrupted):
            with self.assertRaisesRegex(SystemExit, "apply failed"):
                self.run_main("up", FIRST)
            self.assertTrue(self.progress()["recovery"]["verified"], "the rows were compared before the interruption")
            self.assertEqual(self.run_main("up", FIRST), 0)
        self.assertGreaterEqual(self.progress()["timings"][-1]["minutes"], 40, "the interrupted attempt also counts")
        self.assertIsNone(self.progress()["attempt"])
        self.assertEqual(here["restored_from"], self.progress()["recovery"]["database"])
        self.assertEqual(here["tasks"][tasks][0], "database-backup", "the rows are compared before anything can write")
        after = self.final(FIRST)
        self.assertEqual(after["release_images"], self.digests)
        self.assertEqual(here["images"], pushed, "no image is built or pushed")
        self.assertEqual(after["events"], before["events"])
        self.assertEqual(clean_account.workflow_inputs(after), clean_account.workflow_inputs(before), "the input of the workflows is stable")
        self.assertEqual({**persistent, "data_volume": 0}, {**here["state"]["clean-persistent/qa.tfstate"], "data_volume": 0})
        self.run_main("ready", FIRST)
        self.assertEqual([row["operation"] for row in self.progress()["timings"]][-2:], ["down", "up"])
        self.assertIn("foundation", self.progress()["timings"][-1]["steps"])
        # The next teardown needs its own backup.
        self.down()
        self.assertEqual((len(self.rehearsed), self.world.destroyed), (2, 2))

    def test_the_new_services_follow_the_same_lifecycle(self):
        """HM-68: enabled while QA is down, in the backup, and turned off without losing their data."""
        self.install()
        before, photos = self.final(FIRST), self.here["buckets"][f"huellamap-photos-qa-{FIRST}"]
        self.assertFalse({"integration_ecs"} & set(before))
        self.assertNotIn("extra_databases", before["database_bootstrap"])
        photos["incoming/upload"], photos["platform/data-host.json.gz"], photos["raw-posts/1.jpg"] = ((b"x", "image/jpeg"),) * 3
        every = [part for name in clean_account.INTEGRATION for part in ("--set", f"{name}=on")]
        with self.assertRaisesRegex(SystemExit, "Destroy QA with"):
            self.run_main("integration", FIRST, *every)
        self.down()
        stored = [path.name for path in (self.root / "backups").glob("*/s3-reports-v2/*.metadata.json.gpg")]
        self.assertEqual(stored, [hashlib.sha256(b"raw-posts/1.jpg").hexdigest() + ".metadata.json.gpg"], "uploads and platform files are not photos")
        with self.assertRaisesRegex(SystemExit, "from 0 to 720"):
            self.run_main("integration", FIRST, *every, "--scraper-overlap", "721")
        self.run_main("integration", FIRST, *every, "--scraper-overlap", "45")

        with self.assertRaisesRegex(SystemExit, "Store these SecureString parameters first.*deduplication/url.*scraper/session"):
            self.run_main("up", FIRST)
        for names in clean_account.INTEGRATION_SECRETS.values():
            self.here["parameters"] |= {f"/huellamap/qa/{name}": "external" for name in names}
        with self.assertRaisesRegex(SystemExit, "has no image of: map, organization"):
            self.run_main("up", FIRST)
        self.assertIsNone(self.here["database"], "nothing was billed")
        releases = "/huellamap/qa/app/releases/"
        active = releases + self.here["parameters"][releases + "active"]
        manifest = json.loads(self.here["parameters"][active])
        for name, digest in EXTENDED.items():
            manifest["services"].append({"name": name, "repository": f"huellamap/{name}", "digest": digest, "image_config_digest": digest})
            self.here["images"][f"huellamap/{name}", "sealed"] = digest
        self.here["parameters"][active] = json.dumps(manifest)
        self.assertEqual(self.run_main("up", FIRST), 0)
        final = self.final(FIRST)
        self.assertEqual(set(final["integration_ecs"]), {"organization", "scraper", "enrichment", "deduplication"})
        self.assertIn("map", final["projection_ecs"])
        self.assertEqual(final["database_bootstrap"]["extra_databases"], ["map", "organizations", "scraper"])
        self.assertEqual({**self.digests, **EXTENDED}, final["release_images"])
        self.assertEqual(final["integration_ecs"]["scraper"], final["integration_ecs"]["enrichment"], "a service like the others, without a schedule")
        self.assertEqual(final["scraper_overlap_minutes"], 45)
        self.assertIn("scraper-service", self.here["state"]["clean-persistent/qa.tfstate"]["integration_repositories"])
        self.run_main("events", FIRST, "--set", "map_consumer=on", "--set", "external_reports=on")

        self.down()
        backup = clean_account.Vault(max((path.parent for path in (self.root / "backups").glob("*/backup.json")), key=lambda path: path.name))
        self.assertTrue({"db/map.dump", "db/organizations.dump", "db/scraper.dump"} <= set(backup.names("db")))
        self.run_main("integration", FIRST, *[part.replace("=on", "=off") for part in every])
        self.assertEqual(self.run_main("up", FIRST), 0)
        final = self.final(FIRST)
        self.assertFalse({"integration_ecs"} & set(final))
        self.assertNotIn("messaging_role_arn", final["data_host"])
        self.assertFalse(final["events"]["map_consumer"] or final["events"]["external_reports"])
        self.assertEqual(final["database_bootstrap"]["extra_databases"], ["map", "organizations", "scraper"], "the data stays")
        self.assertEqual(final["release_images"], self.digests)

    def test_a_new_account_restores_the_sealed_release_and_then_gets_the_nine_services(self):
        """The backup belongs to a release of four services. The new candidate is installed after the data was verified."""
        self.world.active = SECOND
        self.up(SECOND)
        self.seal(SECOND)
        folder = self.root / "moved"
        self.assertEqual(self.run_main("backup", SECOND, "--output", folder), 0)
        previous = json.dumps(self.world.accounts[SECOND]["state"], sort_keys=True)
        four = dict(self.candidate["images"])
        nine = {**four, **{name: {"archive_sha256": hashlib.sha256(name.encode()).hexdigest(), "image_id": digest}
                           for name, digest in EXTENDED.items()}}

        self.world.active = FIRST
        self.candidate["images"] = nine
        with self.assertRaisesRegex(SystemExit, "does not contain the sealed release qa-sealed"):
            self.up(FIRST, "--restore", folder)
        self.assertFalse(self.world.accounts.get(FIRST, {}).get("state"), "nothing was created")
        self.candidate["images"] = four
        self.assertEqual(self.up(FIRST, "--restore", folder), 0)
        self.assertIn("0 mismatches", self.output)
        self.here = self.world.accounts[FIRST]

        self.down()
        # Session 2A: the approved candidate has the nine, and the Scraper and its secrets wait for session 2B.
        first = [part for name in clean_account.INTEGRATION if name != "scraper" for part in ("--set", f"{name}=on")]
        self.run_main("integration", FIRST, *first)
        self.here["parameters"] |= {f"/huellamap/qa/{name}": "external" for name in clean_account.INTEGRATION_SECRETS["deduplication"]}
        self.candidate["images"] = nine
        self.assertEqual(self.up(FIRST), 0)
        self.assertEqual({*nine, "web"} - {"scraper-service"}, {*self.final(FIRST)["release_images"]} - {"storage-renewer"})
        self.assertNotIn("scraper", self.final(FIRST)["integration_ecs"])
        self.down()
        self.run_main("integration", FIRST, "--set", "scraper=on")
        self.here["parameters"] |= {f"/huellamap/qa/{name}": "external" for name in clean_account.INTEGRATION_SECRETS["scraper"]}
        self.assertEqual(self.up(FIRST), 0)
        self.assertEqual({*nine, "web"}, {*self.final(FIRST)["release_images"]} - {"storage-renewer"})
        self.assertEqual(json.dumps(self.world.accounts[SECOND]["state"], sort_keys=True), previous, "the previous account is untouched")

    def test_the_time_of_a_teardown_includes_its_failed_attempts(self):
        self.install()

        def interrupted(account):
            account.state["attempt"]["began"] = (clean_account.now() - datetime.timedelta(minutes=40)).isoformat()
            account.save()
            raise SystemExit("connection lost")
        with patch.object(clean_account.Account, "release_database", interrupted), self.assertRaisesRegex(SystemExit, "connection lost"):
            self.down()
        self.down()
        self.assertGreaterEqual(self.progress()["timings"][-1]["minutes"], 40)
        self.assertIsNone(self.progress()["attempt"])

    def test_a_teardown_waits_for_the_tasks_that_are_still_stopping(self):
        """HM-57: Keycloak wrote its heartbeat after "down" believed that it had stopped, between the snapshot and the dumps."""
        self.install()
        here = self.world.accounts[FIRST]
        here["running"], here["drain"], snapshots = ["task"], 6, len(here["snapshots"])
        self.assertEqual(self.down(), 0)
        self.assertEqual(here["stopping"], 0)
        self.assertEqual(here["quiet"], ("1", snapshots), "the sessions are checked before the snapshots exist")
        self.assertGreater(len(here["snapshots"]), snapshots)

        # A task that never stops: nothing is backed up or destroyed.
        self.assertEqual(self.run_main("up", FIRST), 0)
        here["running"], here["drain"], snapshots, destroyed = ["task"], 10 ** 6, len(here["snapshots"]), self.world.destroyed
        clock = iter(range(0, 10 ** 7, 120))
        with patch.object(clean_account.time, "monotonic", lambda: next(clock)), self.assertRaisesRegex(SystemExit, "still running"):
            self.down()
        self.assertEqual((len(here["snapshots"]), self.world.destroyed), (snapshots, destroyed))

    def test_the_scraper_stops_before_the_other_services(self):
        """HM-59: no collection may start while the others stop."""
        account, order = clean_account.Account("qa", FIRST), []

        def aws(_service, operation, *args, **_options):
            if operation == "list-services":
                found = ("identity", "web") if args[1].endswith("identity-fargate") else ("enrichment", "reports", "scraper")
                return {"serviceArns": [f"arn:aws:ecs:service/{args[1]}/huellamap-qa-{name}" for name in found]}
            order.append((args[1].rsplit("-", 1)[-1], args[3].rsplit("-", 1)[-1], args[5]))
        with patch.object(account, "aws", aws), patch.object(account, "running_tasks", return_value=0), patch.object(
                account, "instance", return_value=None):
            account.quiesce()
        self.assertEqual(order[0], ("reports", "scraper", "0"))
        self.assertEqual({(name, count) for _, name, count in order}, {(name, "0") for name in (
            "identity", "web", "enrichment", "reports", "scraper")})

    def test_task_shutdown_requires_explicit_stopped_status_after_partial_responses(self):
        account = clean_account.Account("qa", FIRST)
        cluster = f"{account.names}-reports"
        reply = {"tasks": [], "failures": []}
        listed = ["task"]

        def aws(_service, operation, *args):
            if operation == "describe-clusters":
                return {"clusters": [{"clusterName": cluster}],
                        "failures": [{"arn": name, "reason": "MISSING"} for name in args[1:] if name != cluster]}
            if operation == "list-tasks":
                return {"taskArns": listed if args[-1] == "RUNNING" else []}
            self.assertEqual(args[-1], "task")
            return reply

        with patch.object(account, "aws", side_effect=aws):
            self.assertEqual(account.running_tasks(), 1)
            listed.clear()
            reply["failures"] = [{"arn": "task", "reason": "MISSING"}]
            self.assertEqual(account.running_tasks(), 1)
            reply["tasks"] = [{"taskArn": "task", "lastStatus": "STOPPED"}]
            self.assertEqual(account.running_tasks(), 1)
            reply["failures"].clear()
            self.assertEqual(account.running_tasks(), 0)

    def test_a_task_that_ecs_forgets_after_an_hour_stays_confirmed(self):
        """Session 1 in the new account: the bootstrap task was STOPPED in every check, and the teardown refused one hour later because ECS
        still listed it but no longer described it."""
        cluster = "huellamap-qa-reports"
        listed, described = {"RUNNING": [], "STOPPED": ["task/old"]}, {}

        def aws(_service, operation, *args):
            if operation == "describe-clusters":
                return {"clusters": [{"clusterName": cluster}],
                        "failures": [{"arn": name, "reason": "MISSING"} for name in args[1:] if name != cluster]}
            if operation == "list-tasks":
                return {"taskArns": list(listed[args[-1]])}
            tasks = args[args.index("--tasks") + 1:]
            return {"tasks": [{"taskArn": task, "lastStatus": described[task]} for task in tasks if task in described],
                    "failures": [{"arn": task, "reason": "MISSING"} for task in tasks if task not in described]}

        def account():
            new = clean_account.Account("qa", FIRST)
            new.aws = aws
            return new

        described["task/old"] = "STOPPED"
        seen = account()
        self.assertEqual(seen.running_tasks(), 0)
        described.clear()
        self.assertEqual(seen.running_tasks(), 0, "it was STOPPED, and a stopped task never starts again")
        seen.require_stopped_tasks()

        # Another process never saw it STOPPED: MISSING is not a proof, so it refuses and says which task it is.
        with self.assertRaisesRegex(SystemExit, "unconfirmed for 1 ECS tasks: old"):
            account().require_stopped_tasks()
        # A new task blocks, also when ECS forgets it before anybody saw it STOPPED.
        listed["RUNNING"], described["task/new"] = ["task/new"], "DEPROVISIONING"
        self.assertEqual(seen.running_tasks(), 1)
        listed["RUNNING"] = []
        described.clear()
        with self.assertRaisesRegex(SystemExit, "unconfirmed for 1 ECS tasks: new"):
            seen.require_stopped_tasks()
        described["task/new"] = "STOPPED"
        self.assertEqual(seen.running_tasks(), 0)
        # An earlier confirmation is not trusted if ECS says that the task should run.
        listed["RUNNING"], described["task/old"] = ["task/old"], "RUNNING"
        self.assertEqual(seen.running_tasks(), 1)

    def test_teardown_rechecks_checksum_and_version_after_confirmation(self):
        for change, error in (("checksum", "checksum mismatch"), ("version", "version changed"),
                              ("multipart", "checksum mismatch")):
            with self.subTest(change=change):
                self.install()
                original = clean_account.Account.confirm

                def confirm(account, message):
                    original(account, message)
                    if message != "Destroy them?":
                        return
                    key = f"{account.state['recovery']['stamp']}/db/reports.dump.gpg"
                    bucket = self.here["buckets"][account.backups]
                    if change == "version":
                        self.world.backup_versions[key] = "v2"
                    else:
                        contents, kind = bucket[key]
                        bucket[key] = (bytes([contents[0] ^ 1]) + contents[1:], kind)
                        if change == "multipart":
                            self.world.composite_backups.add(key)

                with patch.object(clean_account.Account, "confirm", confirm):
                    self.refused(error)
                self.assertFalse(self.progress().get("destroying"))
                self.world.backup_versions.clear()
                self.world.composite_backups.clear()
                self.run_main("up", FIRST)

    def test_teardown_accepts_legacy_recovery_without_recorded_versions(self):
        self.install()
        confirm = clean_account.Account.confirm

        def use_legacy_recovery(account, message):
            confirm(account, message)
            if message == "Destroy them?":
                recovery = account.state["recovery"]
                recovery.pop("versions")
                for name in ("backup.json", "db/reports.dump.gpg"):
                    key = f"{recovery['stamp']}/{name}"
                    self.world.backup_versions[key] = None
                    self.world.composite_backups.add(key)

        with patch.object(clean_account.Account, "confirm", use_legacy_recovery):
            self.assertEqual(self.down(), 0)
        self.assertEqual(self.world.destroyed, 1)

    def test_interruption_during_final_backup_verification_preserves_deletion_protection(self):
        self.install()
        approved = False
        confirm = clean_account.Account.confirm
        verify = clean_account.Account.verify_downloaded

        def approve(account, message):
            nonlocal approved
            confirm(account, message)
            approved = approved or message == "Destroy them?"

        def interrupt(account, *args):
            if approved:
                raise Interrupted
            return verify(account, *args)

        with (patch.object(clean_account.Account, "confirm", approve),
              patch.object(clean_account.Account, "verify_downloaded", interrupt),
              self.assertRaises(Interrupted)):
            self.down()
        self.assertTrue(approved)
        self.assertEqual(self.world.destroyed, 0)
        self.assertTrue(self.final(FIRST)["postgres_rds"].get("deletion_protection", True))
        self.assertFalse(self.progress().get("destroying"))
        stamp = self.progress()["recovery"]["stamp"]
        self.assertEqual(self.down(), 0)
        self.assertEqual(self.progress()["recovery"]["stamp"], stamp)
        self.assertEqual(self.world.destroyed, 1)

    def final_check(self, prepare):
        """Run prepare(key of a file) right after the last confirmation, so only the verification before the destruction sees it."""
        confirm = clean_account.Account.confirm

        def approve(account, message):
            confirm(account, message)
            if message == "Destroy them?":
                self.world.asked.clear()
                prepare(lambda name: f"{account.state['recovery']['stamp']}/{name}")
        return patch.object(clean_account.Account, "confirm", approve)

    def recovery_files(self):
        """Keys of the backup in S3: every one has to be verified."""
        stamp, bucket = self.progress()["recovery"]["stamp"], self.here["buckets"][f"huellamap-backups-qa-{FIRST}"]
        return {key for key in bucket if key.startswith(f"{stamp}/")}

    def test_every_file_is_verified_before_the_destruction(self):
        self.install()
        with self.final_check(lambda _key: None):
            self.assertEqual(self.down(), 0)
        self.assertGreater(len(self.recovery_files()), clean_account.REQUESTS)
        self.assertLessEqual(self.recovery_files(), set(self.world.asked))

    def test_the_damage_of_any_file_is_detected(self):
        self.install()
        self.down()
        account, bucket = clean_account.Account("qa", FIRST), self.here["buckets"][f"huellamap-backups-qa-{FIRST}"]
        account.load()
        account.verify_recovery()
        for key in sorted(self.recovery_files()):
            contents, kind = bucket[key]
            bucket[key] = (contents[:-1] + bytes([contents[-1] ^ 1]), kind)
            with self.subTest(file=key), self.assertRaisesRegex(SystemExit, "mismatch"):
                account.verify_recovery()
            bucket[key] = (contents, kind)
        account.verify_recovery()

    def test_a_partial_answer_never_counts_as_verified(self):
        # The manifest: without its version, or without anything, it is refused.
        for answer in (b'{"ChecksumType": "FULL_OBJECT", "ChecksumSHA256": "AAAA"}', b"{}", b""):
            with self.subTest(answer=answer):
                self.install()
                with self.final_check(lambda key, answer=answer: self.world.answers.update({key("backup.json"): [(answer, 0)]})):
                    self.refused("version changed: backup.json")
                self.assertFalse(self.progress().get("destroying"))
                self.run_main("up", FIRST)
        # The other files: the download says that it finished, but a file is missing, cut or empty.
        for contents in (None, b"cut", b""):
            with self.subTest(contents=contents):
                self.install()
                with self.final_check(lambda key, contents=contents: self.world.downloads.update({key("db/reports.dump.gpg"): contents})):
                    self.refused("checksum mismatch: db/reports.dump.gpg")
                self.assertFalse(self.progress().get("destroying"))
                self.world.downloads.clear()
                self.run_main("up", FIRST)

    def test_a_file_that_changes_during_the_download_is_not_verified(self):
        self.install()

        def replace(key):
            name = key("db/reports.dump.gpg")
            bucket = self.here["buckets"][f"huellamap-backups-qa-{FIRST}"]
            original = bucket[name][0]

            class Later(dict):
                def get(self, found, default=None):
                    if found == name:
                        bucket[name] = (b"written later", None)
                        return original
                    return default
            self.world.downloads = Later()
        with self.final_check(replace):
            self.refused("changed during its verification")
        self.assertFalse(self.progress().get("destroying"))

    def test_one_failed_request_stops_the_teardown_and_the_retry_verifies_everything_again(self):
        self.install()
        with self.final_check(lambda key: self.world.downloads.update({key("inventory.json.gpg"): lambda: (b"", 1)})):
            self.refused("us-east-1 failed")
        self.assertFalse(self.progress().get("destroying"))
        self.world.downloads.clear()
        stamp = self.progress()["recovery"]["stamp"]
        with self.final_check(lambda _key: None):
            self.assertEqual(self.down(), 0)
        self.assertEqual((self.progress()["recovery"]["stamp"], self.world.destroyed), (stamp, 1))
        self.assertLessEqual(self.recovery_files(), set(self.world.asked))

    def test_one_incomplete_photo_among_many_leaves_no_backup(self):
        self.install()
        photos = self.here["buckets"][f"huellamap-photos-qa-{FIRST}"]
        photos.update({f"reports/{number}/photo.jpg": (b"photo %d" % number, "image/jpeg") for number in range(20)})
        original = clean_account.Account.aws

        def cut(account, *args, **options):
            answer = original(account, *args, **options)
            return answer[:-1] if args[:2] == ("s3", "cp") and args[2].endswith("/reports/13/photo.jpg") else answer
        with patch.object(clean_account.Account, "aws", cut):
            self.refused("not downloaded completely")
        self.assertIsNone(self.progress().get("recovery"))
        self.assertEqual(self.down(), 0)
        self.assertEqual(self.world.destroyed, 1)

    def test_an_incomplete_verification_is_not_a_verification(self):
        self.install()

        def lose(key):
            self.world.downloads.update(dict.fromkeys(sorted(self.recovery_files() - {key("backup.json")})[1:]))
        with self.final_check(lose):
            self.refused("checksum mismatch")

    def test_simultaneous_requests_are_bounded_ordered_and_stop_at_the_first_failure(self):
        lock, state = threading.Lock(), {"now": 0, "most": 0}

        def work(item):
            with lock:
                state["now"] += 1
                state["most"] = max(state["most"], state["now"])
            threading.Event().wait(0.05 if item % 2 else 0.01)  # The tests replace time.sleep.
            with lock:
                state["now"] -= 1
            return item
        self.assertEqual(list(clean_account.each(work, range(30))), list(range(30)))
        self.assertEqual((clean_account.REQUESTS, state["now"]), (6, 0))
        self.assertTrue(1 < state["most"] <= 6, state["most"])
        self.assertEqual(list(clean_account.each(work, [])), [])

        started = []

        def fails(item):
            started.append(item)
            if item == 3:
                raise SystemExit("request 3 failed")
            return item
        with self.assertRaisesRegex(SystemExit, "request 3 failed"):
            list(clean_account.each(fails, range(100)))
        self.assertLess(len(started), 3 + 2 * clean_account.REQUESTS)

    def test_photo_keys_round_trip_without_collisions_and_legacy_restore_still_works(self):
        folder = self.backup()
        source = self.world.accounts[SECOND]["buckets"][f"huellamap-photos-qa-{SECOND}"]
        objects = {"reports/a__b.jpg": (b"flat", "image/jpeg"),
                   "reports/a/b.jpg": (b"nested", "image/png"),
                   "reports/á.metadata.json": (b"suffix", "image/jpeg")}
        self.world.active = SECOND
        source.update(objects)
        folder = folder.parent / "colliding-photos"
        self.run_main("backup", SECOND, "--output", folder)
        source.clear()
        vault = clean_account.Vault(folder)
        vault.write("s3-reports/reports__legacy.jpg", b"legacy")
        vault.write("s3-reports/reports__legacy.jpg.metadata.json", b'{"ContentType":"image/jpeg"}')
        clean_account.Account("qa", SECOND).restore_photos(vault)
        self.assertEqual(source, {**objects, "reports/legacy.jpg": (b"legacy", "image/jpeg"),
                                  "reports/1/photo.jpg": (b"photo", "image/jpeg")})

    def test_the_organization_role_uses_the_realm_task(self):
        self.install()
        here = self.world.accounts[FIRST]
        self.assertEqual(self.run_main("e2e-role", FIRST), 0)
        self.assertIn('"hm57-e2e-org-9d7cfd", "ORGANIZATION"', here["commands"][0])
        self.assertNotIn("ADMIN_SECRET=", here["commands"][0])

        # A failed task is always followed by the normal one, which deletes the temporary administrator.
        tool, tasks = clean_account.script("run-database-bootstrap"), []

        def failed(_config, definition, _containers, _timeout, overrides=()):
            tasks.append(bool(overrides))
            if overrides:
                raise SystemExit("The task failed")
        original = clean_account.script
        tool.run_task = failed
        with patch.object(clean_account, "script", lambda name: tool if name == "run-database-bootstrap" else original(name)):
            with self.assertRaisesRegex(SystemExit, "The task failed"):
                self.run_main("e2e-role", FIRST)
        self.assertEqual(tasks, [True, False])
        self.assertIn("The temporary administrator was deleted", self.failed_output)

        def nothing_works(*_args):
            raise SystemExit("ECS is not available")
        tool.run_task = nothing_works
        with patch.object(clean_account, "script", lambda name: tool if name == "run-database-bootstrap" else original(name)):
            with self.assertRaisesRegex(SystemExit, "not available"):
                self.run_main("e2e-role", FIRST)
        self.assertIn("CLEANUP NOT CONFIRMED", self.failed_output)

        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.run_main("e2e-role", SECOND, environment="prod")
        self.down()
        with self.assertRaisesRegex(SystemExit, "not running"):
            self.run_main("e2e-role", FIRST)

    # Four parts, so they can run at the same time. Together they stop at every call.
    def test_every_interruption_of_a_cycle_can_be_resumed_1(self):
        self.interrupt_every_call(1)

    def test_every_interruption_of_a_cycle_can_be_resumed_2(self):
        self.interrupt_every_call(2)

    def test_every_interruption_of_a_cycle_can_be_resumed_3(self):
        self.interrupt_every_call(3)

    def test_every_interruption_of_a_cycle_can_be_resumed_4(self):
        self.interrupt_every_call(4)

    def interrupt_every_call(self, first):
        self.install()
        start = copy.deepcopy(self.world.accounts)
        self.world.calls = 0
        self.down()
        middle = self.world.calls
        self.run_main("up", FIRST)
        expected, total = clean_account.workflow_inputs(self.final(FIRST)), self.world.calls
        for step in range(first, total + 1, 4):
            self.world.accounts = copy.deepcopy(start)
            self.here, self.world.destroyed = self.world.accounts[FIRST], 0
            self.world.calls, self.world.stop_at = 0, step
            with self.subTest(step=step, operation="down" if step <= middle else "up"):
                with self.assertRaises(Interrupted):
                    self.down()
                    self.run_main("up", FIRST)
                self.world.stop_at = None
                self.unlock()
                if self.world.destroyed == 0 or self.progress()["lifecycle"] == "stopping":
                    self.down()
                self.assertEqual(self.world.destroyed, 1)
                self.run_main("up", FIRST)
                self.assertEqual(clean_account.workflow_inputs(self.final(FIRST)), expected)
                self.assertTrue(self.progress()["recovery"]["verified"])
                self.assertEqual(self.here["database"], "available")
                self.run_main("ready", FIRST)

    def refused(self, message, exists=True):
        with self.assertRaisesRegex(SystemExit, message):
            self.down()
        self.assertEqual(self.world.destroyed, 0)
        if exists:
            self.assertIsNotNone(self.here["database"])
            self.assertTrue(self.final(FIRST)["postgres_rds"].get("deletion_protection", True))
        self.assertNotIn("bootstrap/qa.lock", self.here["buckets"][f"huellamap-tfstate-{FIRST}-us-east-1"])

    def test_nothing_is_destroyed_without_a_verified_backup(self):
        self.install()
        self.world.damage = {"reports.dump": b"PGDMP changed"}
        self.refused("does not match its hashes")
        self.world.damage, self.world.snapshot_status = None, "failed"
        self.refused("snapshots are not ready")
        self.world.snapshot_status = "available"

        def differs(_vault):
            raise SystemExit("The restored data does not match the backup: reports")
        with patch.object(clean_account, "rehearse", differs):
            self.refused("does not match the backup")
        upload = clean_account.Account.upload_backup

        def lost(account, folder, stamp):
            versions = upload(account, folder, stamp)
            self.here["buckets"][account.backups].pop(f"{stamp}/db/reports.dump.gpg")
            return versions
        with patch.object(clean_account.Account, "upload_backup", lost):
            self.refused("version changed: db/reports.dump.gpg")
        # A writer that starts during the backup.
        with patch.object(clean_account.Account, "quiesce", lambda account: self.here["running"].append("task")):
            self.refused("Shutdown is unconfirmed")
        # The logs could not be saved.
        self.here["running"] = []
        with patch.object(clean_account.Account, "preserve_evidence", side_effect=SystemExit("no logs")):
            self.refused("no logs")
        self.assertFalse(self.progress().get("destroying"))
        # The interrupted teardown can also be abandoned.
        self.here["running"], self.here["database"] = [], "stopped"
        self.assertEqual(self.run_main("up", FIRST), 0)
        self.assertEqual((self.here["database"], self.here["hosts"]["data"]["State"]["Name"]), ("available", "running"))

    def test_a_plan_with_anything_else_is_refused_before_the_backup(self):
        self.install()
        for row, reason in (
                (change("module.networking.aws_vpc.this", "delete"), "it is persistent"),
                (change("aws_ebs_volume.data", "delete"), "it is persistent"),
                (change("aws_dynamodb_table.new", "delete"), "not classified"),
                (change("aws_instance.one", "delete", "create"), "not a deletion"),
                (change("aws_security_group.one", "delete", before={"id": "vpc-1"}), "persistent state owns it"),
                (change("aws_lb.one", "delete", before={"arn": f"arn:aws:elasticloadbalancing:us-east-1:{SECOND}:loadbalancer/one"}), "another account"),
                (change("aws_lb.one", "delete", before={"tags_all": {"Environment": "prod"}}), "another environment")):
            with self.subTest(reason=reason):
                self.world.extra_deletions = [row]
                self.refused(reason)
        self.assertEqual((self.rehearsed, self.here["snapshots"], self.here["hosts"]["data"]["State"]["Name"]), ([], [], "running"))

    def test_an_update_never_deletes_a_persistent_resource(self):
        """For example, with the separated input and a state that still holds the network."""
        self.install()
        applied = len(self.world.applied)
        self.run_main("events", FIRST, "--set", "outbox=off")
        for kind in sorted(disposable.PERSISTENT):
            with patch.object(World, "changes", [change(f"module.old.{kind}.one", "delete")]), self.subTest(kind=kind), \
                    self.assertRaisesRegex(SystemExit, "protected resources"):
                self.run_main("events", FIRST, "--set", "outbox=on")
        self.assertEqual(len(self.world.applied), applied + 1)

    def test_only_the_reviewed_qa_account_can_be_destroyed(self):
        self.world.active = SECOND
        self.up(SECOND)
        with self.assertRaisesRegex(SystemExit, "Only the QA account"):
            self.run_main("down", SECOND, "--output", self.root / "backups")
        for command in ("down", "split", "ready"):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                self.run_main(command, SECOND, environment="prod")
        self.world.active = FIRST
        with self.assertRaisesRegex(SystemExit, f"belong to account {FIRST}"):
            self.run_main("down", SECOND, "--output", self.root / "backups")
        self.assertEqual(self.world.destroyed, 0)

    def test_deployments_and_operations_exclude_each_other(self):
        self.install()
        self.world.deployments = [(".github/workflows/deploy-qa.yml@refs/heads/qa", "workflow_dispatch", "https://github.com/run/1")]
        self.refused("https://github.com/run/1")
        self.world.deployments = [(".github/workflows/terraform.yml", "pull_request", "a"), (".github/workflows/ci.yml", "push", "b")]
        locks = self.here["buckets"][f"huellamap-tfstate-{FIRST}-us-east-1"]
        locks["bootstrap/qa.lock"] = (json.dumps({"operation": "up", "started": "2026-01-01"}).encode(), None)
        for command in (("down", "--output", self.root / "x"), ("up",), ("backup", "--output", self.root / "x"), ("ready",)):
            with self.assertRaisesRegex(SystemExit, "is running since 2026-01-01"):
                self.run_main(command[0], FIRST, *command[1:])
        self.assertIn("bootstrap/qa.lock", locks, "a lock of another computer is never removed")
        self.run_main("unlock", FIRST)
        self.assertEqual(self.down(), 0)

    def test_a_failed_destruction_continues(self):
        self.install()
        self.world.failed_destroys = 3
        self.refused("could not be destroyed", exists=False)
        self.world.balancers = ("huellamap-qa-alb",)
        with self.assertRaisesRegex(SystemExit, "teardown is not finished"):
            self.run_main("up", FIRST)
        with self.assertRaisesRegex(SystemExit, "still exist and cost money: huellamap-qa-alb"):
            self.down()
        self.world.balancers = ()
        self.assertEqual(self.down(), 0)
        self.assertEqual((len(self.rehearsed), self.world.destroyed), (1, 1), "the same backup is used")

    def test_a_reconstruction_needs_its_backup_and_its_release(self):
        self.install()
        self.down()
        applied = len(self.world.applied)
        self.world.snapshot_status = "deleted"
        with self.assertRaisesRegex(SystemExit, "snapshots of the last backup"):
            self.run_main("up", FIRST)
        self.world.snapshot_status = "available"
        images = dict(self.here["images"])
        self.here["images"].pop(("huellamap/web", "sealed"))
        with self.assertRaisesRegex(SystemExit, "web: the registry does not hold"):
            self.run_main("up", FIRST)
        self.here["images"] = images
        self.assertEqual(len(self.world.applied), applied, "nothing is billed before these checks")
        self.world.wrong_image = "sha256:" + "0" * 64
        with self.assertRaisesRegex(SystemExit, "instead of the approved"):
            self.run_main("up", FIRST)
        with self.assertRaisesRegex(SystemExit, "not running"):
            self.run_main("ready", FIRST)
        self.world.wrong_image = None
        self.assertEqual(self.run_main("up", FIRST), 0)

    def test_a_reconstruction_verifies_every_file_of_its_backup_before_anything_is_billed(self):
        self.install()
        self.down()
        applied, bucket = len(self.world.applied), self.here["buckets"][f"huellamap-backups-qa-{FIRST}"]
        stamp = self.progress()["recovery"]["stamp"]
        original = dict(bucket)
        for name in sorted(key for key in original if key.startswith(f"{stamp}/")):
            for error, change in (("does not|checksum", lambda key: bucket.update({key: (original[key][0] + b"x", None)})),
                                  ("version", lambda key: self.world.backup_versions.update({key: "v2"})),
                                  ("missing|version", lambda key: bucket.pop(key))):
                with self.subTest(name=name, error=error):
                    change(name)
                    with self.assertRaisesRegex(SystemExit, f"{error}|failed"):
                        self.run_main("up", FIRST)
                    bucket.update(original)
                    self.world.backup_versions.clear()
        self.assertEqual(len(self.world.applied), applied)
        self.assertEqual(self.run_main("up", FIRST), 0)

    def test_a_backup_bucket_without_versioning_is_verified_and_a_failed_start_can_be_closed(self):
        """The bucket of QA: HEAD gives no version, and the list of versions says "null"."""
        self.install()

        class Unversioned(dict):
            def get(self, _key, _default=None):
                return None
        self.world.backup_versions = Unversioned()
        self.down()
        recovery = self.progress()["recovery"]
        self.assertEqual(set(recovery["versions"].values()), {None})
        bucket, key = self.here["buckets"][f"huellamap-backups-qa-{FIRST}"], f"{recovery['stamp']}/db/reports.dump.gpg"
        original, applied = bucket[key], len(self.world.applied)
        for change, error in ((lambda: bucket.update({key: (original[0] + b"x", None)}), "checksum mismatch"),
                              (lambda: bucket.pop(key), "version changed: db/reports.dump.gpg")):
            change()
            with self.assertRaisesRegex(SystemExit, error):
                self.run_main("up", FIRST)
            bucket[key] = original
        self.assertEqual(len(self.world.applied), applied)
        # "down" closes the failed start with the same backup, and the next "up" is measured from its own beginning.
        self.assertEqual(self.down(), 0)
        self.assertEqual((self.progress()["recovery"]["stamp"], self.progress()["attempt"]), (recovery["stamp"], None))
        self.assertEqual(self.run_main("up", FIRST), 0)

    def test_the_services_wait_for_the_data_host_and_the_address_for_the_comparison(self):
        self.install()
        self.down()
        order, names = [], ("apply", "compare_recovery", "database_host", "check_dns", "realm", "wait_for_host")
        with contextlib.ExitStack() as stack:
            for name in names:
                original = getattr(clean_account.Account, name)

                def record(account, *args, _name=name, _original=original, **kwargs):
                    result = _original(account, *args, **kwargs)
                    order.append(" ".join([_name, *(value for value in args if isinstance(value, str))]))
                    return result
                stack.enter_context(patch.object(clean_account.Account, name, record))
            self.run_main("up", FIRST)
        address = "database_host database.example.us-east-1.rds.amazonaws.com"
        self.assertEqual(order[:11], ["database_host pending", "apply foundation", "check_dns", "compare_recovery", "apply data", address,
                                      "check_dns", "apply identity", "realm", "wait_for_host", "apply services"])

    def test_restored_rows_that_differ_stop_the_reconstruction(self):
        self.install()
        self.down()
        read = clean_account.Account.read_databases

        def changed(account, names, dump=True):
            dumps, inventory = read(account, names, dump)
            inventory["reports"]["public.reports_table"][0] += 1
            return dumps, inventory
        with patch.object(clean_account.Account, "read_databases", changed), self.assertRaisesRegex(SystemExit, "reports: public.reports_table"):
            self.run_main("up", FIRST)
        self.assertNotIn("identity_ecs", self.final(FIRST))
        # Nothing wrote to the restored database, so the teardown reuses the original backup.
        self.assertEqual(self.down(), 0)
        self.assertEqual(len(self.rehearsed), 1)
        # The dumps are the alternative to the snapshot.
        folder = self.rehearsed[0]
        self.assertEqual(self.run_main("up", FIRST, "--restore", folder), 0)
        self.assertIsNone(self.here["restored_from"])
        self.assertEqual([item["name"] for item in next(dumps for name, dumps in self.here["tasks"] if name == "database" and dumps)], list(clean_account.DATABASES))

    def shared_state(self):
        """State of QA before the separation."""
        def row(kind, name, identifier, module=None, index=None):
            item = {"attributes": {"id": identifier}, **({"index_key": index} if index is not None else {})}
            return {"mode": "managed", "type": kind, "name": name, "instances": [item], **({"module": module} if module else {})}
        return {"version": 4, "lineage": "one", "serial": 5, "resources": [
            row("aws_vpc", "this", "vpc-1", "module.networking"), row("aws_ecr_repository", "this", "web", "module.ecr", "web"),
            row("aws_acm_certificate", "public", "certificate", index=0), row("aws_s3_bucket_policy", "report_photos", "photos", index=0),
            row("aws_ebs_volume", "this", "vol-1", "module.data_host[0]"), row("aws_instance", "this", "i-1", "module.data_host[0]"),
            row("aws_lb", "this", "alb", "module.load_balancer"), row("terraform_data", "account_guard", "guard")]}

    OLD, COPY = "clean-platform/qa.tfstate", "clean-platform/qa.before-split.tfstate"

    def before_the_separation(self):
        original = json.dumps(self.shared_state()).encode()
        state = {"stage": "running", "host": "map.example.org", "ami_id": "ami-1", "academy_lab_role": True, "images": CONTENT,
                 "certificate_arn": "one"}
        self.world.accounts.clear()
        self.here = self.world.here
        self.bucket = self.here["buckets"][f"huellamap-tfstate-{FIRST}-us-east-1"] = {
            "bootstrap/qa.json": (json.dumps(state).encode(), None), self.OLD: (original, None)}
        return original

    def test_the_states_are_separated_without_losing_a_resource(self):
        original = self.before_the_separation()
        resources = disposable.content(json.loads(original))
        with self.assertRaisesRegex(SystemExit, "Use the split command"):
            self.up(FIRST)
        with self.assertRaisesRegex(SystemExit, "Use the split command"):
            self.down()
        def content():
            return {key: value for key, value in self.bucket.items() if key != "bootstrap/qa-session.json"}
        untouched = content()
        self.run_main("split", FIRST)
        self.assertEqual((self.here["state"], content()), ({}, untouched), "a rehearsal changes nothing")
        for rows, target in (([change("aws_subnet.one", "delete", "create")], "persistent_changes"),
                             ([change("module.postgres_rds[0].aws_db_instance.this", "delete", "create")], "changes")):
            with patch.object(World, target, rows), self.assertRaisesRegex(SystemExit, "real resources|must stay"):
                self.run_main("split", FIRST, "--apply")
            self.assertEqual((self.here["state"], content()), ({}, untouched))
        # The teardown would refuse this RDS after its backup, so the rehearsal says it before.
        for after, blocked in (({"engine_version": "17"}, True), ({"skip_final_snapshot": True}, False)):
            with patch.object(World, "changes", [change(DATABASE, "update", before={"engine_version": "16", "skip_final_snapshot": False}, after=after)]):
                if blocked:
                    with self.assertRaisesRegex(SystemExit, "first teardown would refuse it: engine_version"):
                        self.run_main("split", FIRST, "--apply")
                else:
                    self.run_main("split", FIRST)
        # A freeze that is missing, or a run that started before it.
        for name in disposable.INCOMPATIBLE:
            self.world.workflows[name] = "active"
            with self.assertRaisesRegex(SystemExit, f"not frozen.*{name}"):
                self.run_main("split", FIRST, "--apply")
            self.world.workflows[name] = "disabled_manually"
        with patch.object(clean_account.Account, "no_deployments", side_effect=[None, SystemExit("a run")]), self.assertRaisesRegex(SystemExit, "a run"):
            self.run_main("split", FIRST, "--apply")
        self.assertEqual((self.here["state"], content()), ({}, untouched))
        self.bucket[self.OLD + ".tflock"] = (b"{}", None)
        with self.assertRaisesRegex(SystemExit, "holds the lock of the old state"):
            self.run_main("split", FIRST, "--apply")
        self.before_the_separation()
        self.world.calls = 0
        self.run_main("split", FIRST, "--apply")
        total = self.world.calls
        for step in range(1, total + 1):
            self.before_the_separation()
            self.world.calls, self.world.stop_at = 0, step
            with self.subTest(step=step):
                with self.assertRaises(Interrupted):
                    self.run_main("split", FIRST, "--apply")
                if self.bucket[self.OLD][0] != original:
                    self.assertEqual(self.bucket[self.COPY][0], original, "the old path is only closed after the copy")
                self.assertTrue(self.bucket[self.OLD][0] == original or not self.old_code_can_work())
                self.world.stop_at = None
                self.unlock()
                self.run_main("split", FIRST, "--apply")
                platform, persistent = (self.here["state"][f"clean-{name}/qa.tfstate"] for name in ("disposable", "persistent"))
                self.assertEqual({kind for kind, _ in disposable.content(platform)}, {"aws_instance", "aws_lb"})
                self.assertEqual(disposable.content(platform, persistent), resources)
                self.assertEqual(self.progress()["persistent"], PERSISTENT)
                self.assertEqual(self.bucket[self.COPY][0], original)
                self.assertFalse(self.old_code_can_work())
                self.assertFalse([key for key in self.here["state"] if "rehearsal" in key])
        with self.assertRaisesRegex(SystemExit, "not running"):
            self.run_main("ready", FIRST)

    def old_code_can_work(self):
        return json.loads(self.bucket[self.OLD][0])["version"] <= 4

    def test_nothing_continues_while_an_older_workflow_could_work(self):
        self.install()
        bucket = self.here["buckets"][f"huellamap-tfstate-{FIRST}-us-east-1"]
        self.assertEqual(json.loads(bucket[self.OLD][0]), clean_account.FENCE, "a new installation is closed from the beginning")
        self.assertNotIn(self.OLD, self.here["state"])
        # Somebody removes it: only "up" closes it again.
        bucket.pop(self.OLD)
        self.refused("old state path is open")
        self.run_main("up", FIRST)
        self.assertEqual(json.loads(bucket[self.OLD][0]), clean_account.FENCE)
        # An older workflow already created something there. It is never overwritten.
        bucket[self.OLD] = (json.dumps(self.shared_state()).encode(), None)
        self.refused("holds a real Terraform state")
        with self.assertRaisesRegex(SystemExit, "holds a real Terraform state"):
            self.run_main("up", FIRST)
        self.assertEqual(json.loads(bucket[self.OLD][0]), self.shared_state())

    def test_an_environment_without_the_separation_can_still_be_saved(self):
        account = clean_account.Account("qa", FIRST)
        account.state = {"stage": "running"}
        self.assertEqual(account.state_key("platform"), self.OLD)
        account.state = {"stage": "running", "persistent": PERSISTENT}
        self.assertEqual(account.state_key("platform"), "clean-disposable/qa.tfstate")
        account = clean_account.Account("prod", FIRST)
        account.state = {"stage": "running"}
        self.assertEqual(account.state_key("platform"), "clean-platform/prod.tfstate")

    # --- Session ---
    def session(self, remaining, *args):
        """From here the time is real: nothing records a new session by itself."""
        self.new_session = False
        return self.run_main("session", FIRST, "--remaining", remaining, *args)

    def guards(self):
        return [json.loads(line) for line in (self.root / "work" / f"qa-{FIRST}" / "guards.log").read_text(encoding="utf-8").splitlines()]

    def contained(self):
        here = self.here
        self.assertEqual((here["database"], here["running"], here["reports"]), ("stopped", [], 0))
        self.assertEqual({host["State"]["Name"] for host in here["hosts"].values()}, {"stopped"})
        self.assertEqual(self.world.destroyed, 0)

    def test_nothing_long_starts_without_time_to_destroy_it(self):
        self.install()
        applied = len(self.world.applied)
        self.session("0:55")
        for command in (("up",), ("events", "--set", "outbox=off"), ("ready", "--minutes", "30")):
            with self.subTest(command=command), self.assertRaisesRegex(SystemExit, "not enough session time"):
                self.run_main(command[0], FIRST, *command[1:])
        self.run_main("ready", FIRST)
        self.assertEqual(len(self.world.applied), applied)
        self.assertEqual((self.progress()["lifecycle"], self.here["database"]), ("up", "available"))
        blocked = [row for row in self.guards() if not row["allowed"]]
        self.assertEqual([row["operation"] for row in blocked], ["up", "events", "deployment"])
        self.assertTrue(all(row["time"].startswith("2026-01-02T") and "minutes left" in row["reason"] for row in blocked))

    def test_an_unknown_or_finished_session_allows_nothing(self):
        self.install()
        self.session("4:00")
        self.clock += datetime.timedelta(hours=5)
        for command in (("ready",), ("up",), ("down", "--output", self.root / "x")):
            with self.assertRaisesRegex(SystemExit, "recorded session ended"):
                self.run_main(command[0], FIRST, *command[1:])
        self.here["buckets"][f"huellamap-tfstate-{FIRST}-us-east-1"].pop("bootstrap/qa-session.json")
        (self.root / "work" / f"qa-{FIRST}" / "session.json").unlink()
        with self.assertRaisesRegex(SystemExit, "is not recorded"):
            self.run_main("ready", FIRST)
        self.assertEqual(self.world.destroyed, 0)
        for wrong in ("4:30", "0:00", "soon"):
            with self.assertRaises(SystemExit):
                self.session(wrong)
        with self.assertRaisesRegex(SystemExit, "time zone"):
            self.run_main("session", FIRST, "--ends", "2026-01-02T08:00:00")

    def test_a_short_teardown_makes_the_backup_first_and_does_not_destroy(self):
        self.install()
        # Enough for the backup. It then takes longer than expected.
        self.session("0:40")
        backup = clean_account.Account.backup

        def slow(*args, **kwargs):
            result = backup(*args, **kwargs)
            self.clock += datetime.timedelta(minutes=15)
            return result
        with patch.object(clean_account.Account, "backup", slow), self.assertRaisesRegex(SystemExit, "backup is verified, but there is no time"):
            self.down()
        self.contained()
        self.assertEqual(len(self.rehearsed), 1)
        self.assertEqual([(row["operation"], row["allowed"]) for row in self.guards()][-4:],
                         [("verified backup", True), ("complete teardown", False), ("destruction", False), ("contain", True)])
        # The next session starts the hosts, so something could write: the backup is made again.
        self.world.aws(["ec2", "start-instances", "--instance-ids", self.here["hosts"]["data"]["InstanceId"]], None, {})
        self.session("3:55")
        self.assertEqual(self.down(), 0)
        self.assertEqual((len(self.rehearsed), self.world.destroyed, self.progress()["contained"]), (2, 1, None))
        self.assertEqual(self.run_main("up", FIRST), 0)

    def test_a_destruction_that_runs_out_of_time_continues_in_the_next_session(self):
        self.install()
        self.session("1:00")

        def fails(_account, *_args, **_options):
            self.clock += datetime.timedelta(minutes=45)
            return subprocess.CompletedProcess([], 1)
        release = clean_account.Account.release_database

        def released(account):
            release(account)
            patcher.start()
        patcher = patch.object(clean_account.Account, "apply_plan", fails)
        with patch.object(clean_account.Account, "release_database", released), self.assertRaisesRegex(SystemExit, "destruction is not finished"):
            self.down()
        patcher.stop()
        self.contained()
        self.assertTrue(self.progress()["destroying"])
        self.session("3:55")
        with self.assertRaisesRegex(SystemExit, "teardown is not finished"):
            self.run_main("up", FIRST)
        # RDS is stopped, so it must start before Terraform can delete it.
        self.assertEqual(self.down(), 0)
        self.assertEqual((len(self.rehearsed), self.world.destroyed), (1, 1), "nothing could write, so the same backup is used")

    def test_without_time_for_a_backup_it_only_contains(self):
        self.install()
        self.session("0:20")
        self.refused("no time for a verified backup")
        self.contained()
        self.assertEqual((self.rehearsed, self.here["snapshots"]), ([], []))
        with self.assertRaisesRegex(SystemExit, "not running"):
            self.run_main("ready", FIRST)
        self.session("3:55")
        self.assertEqual(self.run_main("up", FIRST), 0, "it can also be started again")
        self.assertEqual({host["State"]["Name"] for host in self.here["hosts"].values()}, {"running"})

    def test_a_contained_reconstruction_continues_without_restoring_again(self):
        """Session 2A: AWS refused one resource of the services, and the next lab session continues."""
        self.install()
        self.down()
        self.session("3:40")
        apply, compare, compared = clean_account.Account.apply, clean_account.Account.compare_recovery, []

        def refused(account, stage):
            if stage == "services":
                account.save(stage=stage)
                raise SystemExit("terraform apply failed")
            return apply(account, stage)

        def counted(account):
            compared.append(1)
            return compare(account)
        with patch.object(clean_account.Account, "compare_recovery", counted):
            with patch.object(clean_account.Account, "apply", refused), self.assertRaisesRegex(SystemExit, "terraform apply failed"):
                self.run_main("up", FIRST)
            destroyed, restored = self.world.destroyed, self.here["restored_from"]
            self.assertEqual(self.run_main("contain", FIRST), 0)
            self.assertEqual((self.here["database"], self.progress()["lifecycle"]), ("stopped", "starting"))
            self.clock += datetime.timedelta(hours=6)
            self.session("3:55")
            self.assertEqual(self.run_main("up", FIRST), 0)
        self.assertEqual((len(compared), self.world.destroyed, self.here["restored_from"]), (1, destroyed, restored))
        self.assertEqual((self.progress()["lifecycle"], self.progress()["contained"]), ("up", None))
        # The services already wrote, so the teardown needs a new backup.
        backups = len(self.rehearsed)
        self.assertEqual(self.down(), 0)
        self.assertEqual(len(self.rehearsed), backups + 1)

    def test_containment_deletes_load_balancers_only_when_asked(self):
        self.install()
        self.world.balancers = ("huellamap-qa-alb", "huellamap-prod-alb", "another-project")
        self.run_main("contain", FIRST)
        self.contained()
        self.assertEqual(len(self.world.balancers), 3)
        with patch.object(World, "gh", lambda *_: (b"", 1)):
            self.run_main("contain", FIRST, "--delete-load-balancers")
        self.assertIn("running deployments are unknown", self.output)
        self.assertEqual(self.world.balancers, ("huellamap-prod-alb", "another-project"))
        self.assertEqual(self.down(), 0)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.run_main("contain", FIRST, environment="prod")

    def test_containment_waits_for_the_real_states(self):
        self.install()
        # The first requests do nothing, so they must be repeated.
        self.world.ignored = {"stop-instances": 2, "stop-db-instance": 3, "update-service": 1}
        self.assertEqual(self.run_main("contain", FIRST), 0)
        self.contained()
        self.assertIn("AWS confirms", self.output)
        self.assertTrue(self.progress()["contained"]["confirmed"])

    def test_containment_never_claims_what_aws_does_not_confirm(self):
        self.install()
        self.world.ignored = {"stop-db-instance": 10 ** 6}
        with patch.object(clean_account.time, "sleep", lambda seconds: setattr(self, "clock", self.clock + datetime.timedelta(seconds=seconds))):
            self.assertEqual(self.run_main("contain", FIRST), 1)
            self.assertIn("AWS still reports RDS (available)", self.output)
            self.assertNotIn("AWS confirms", self.output)
            self.assertIsNone(self.progress()["contained"]["confirmed"])
            self.session("0:20")
            self.refused("NOT confirmed as stopped")
        # The session ends while it waits.
        self.session("0:20")
        with patch.object(clean_account.time, "sleep", lambda _s: setattr(self.world, "valid", False)), self.assertRaisesRegex(SystemExit, "expired"):
            self.run_main("contain", FIRST)
        self.assertRegex(self.guards()[-1]["reason"], "NOT confirmed: RDS")
        self.assertFalse(self.guards()[-1]["allowed"])

    def test_hosts_that_a_new_session_restarts_are_not_waited_for_again(self):
        self.install()
        self.down()
        with patch.object(clean_account.Account, "migrate_reports", side_effect=SystemExit("interrupted")), self.assertRaises(SystemExit):
            self.run_main("up", FIRST)
        state = self.progress()
        self.assertEqual(state["stage"], "services")
        for host in self.here["hosts"].values():
            self.world.aws(["ec2", "start-instances", "--instance-ids", host["InstanceId"]], None, {})
        waited = []
        original = clean_account.Account.parameters
        with patch.object(clean_account.Account, "parameters", lambda this, names, since=None: waited.append(since) or original(this, names, since)):
            self.assertEqual(self.run_main("up", FIRST), 0)
        self.assertIn(clean_account.moment(CREATED), waited)

    def test_a_failed_verification_blocks_and_alerts(self):
        self.install()
        sent = []
        self.world.damage = {"reports.dump": b"PGDMP changed"}
        original = self.world.urlopen

        def urlopen(request, **options):
            if getattr(request, "full_url", "") == "https://alerts.example/hook":
                sent.append(json.loads(request.data)["text"])
                raise OSError("the alert service is down")
            return original(request, **options)
        with patch.dict(os.environ, {"HUELLAMAP_ALERT_WEBHOOK": "https://alerts.example/hook"}), \
                patch.object(clean_account.urllib.request, "urlopen", urlopen):
            self.refused("does not match its hashes")
        self.assertEqual((self.guards()[-1]["operation"], self.guards()[-1]["allowed"]), ("destruction", False))
        self.assertRegex(sent[-1], "destruction was blocked, the backup was not verified")

    def test_expired_credentials_and_a_finished_session_are_different(self):
        self.install()
        self.session("3:00")
        self.world.valid = False
        for error, hours, message in (
                (b"An error occurred (ExpiredToken) when calling the ListObjectsV2 operation", 0, "credentials .* expired, but the session has"),
                (b"explicit deny in an identity-based policy: arn:aws:iam::1:policy/voc-cancel-cred", 0, "lab was probably stopped"),
                (b"An error occurred (ExpiredToken) when calling the ListObjectsV2 operation", 4, "Academy session ended at")):
            self.world.error, self.clock = error, self.clock + datetime.timedelta(hours=hours)
            with self.subTest(message=message), self.assertRaisesRegex(SystemExit, message):
                self.down()
        self.run_main("session", FIRST)
        self.assertIn("The session has ended", self.output, "the time is known without AWS")
        # A resource that does not exist is not a problem of the credentials.
        self.assertIsNone(clean_account.Account("qa", FIRST).explain("An error occurred (404): Not Found"))

    def test_credentials_that_expire_at_any_moment_lose_nothing(self):
        """Every later call fails too, also the ones that clean up. This is the real end of a session."""
        self.install()
        start, balancers = copy.deepcopy(self.world.accounts), self.world.balancers
        self.world.calls = 0
        self.down()
        total = self.world.calls
        for step in range(2, total + 1, 3):
            self.world.accounts = copy.deepcopy(start)
            self.here, self.world.destroyed, self.world.balancers = self.world.accounts[FIRST], 0, balancers
            self.world.calls, self.world.expires_at, self.world.valid = 0, step, True
            with self.subTest(step=step):
                try:
                    self.down()
                except SystemExit as error:
                    # The second one is a temporary bucket, which the next run deletes.
                    self.assertRegex(str(error), "credentials .* expired|CLEANUP NOT CONFIRMED")
                self.world.expires_at, self.world.valid = float("inf"), True
                if self.world.destroyed:
                    self.assertTrue(self.here["snapshots"])
                self.unlock()
                self.assertEqual(self.down(), 0)
                self.assertEqual((self.world.destroyed, self.progress()["lifecycle"]), (1, "down"))
                self.assertNotIn(f"huellamap-restore-qa-{FIRST}", self.here["buckets"])

    def test_an_abandoned_teardown_never_reuses_its_old_backup(self):
        self.install()
        self.session("0:40")
        with patch.object(clean_account.Account, "preserve_evidence", side_effect=SystemExit("stop here")), self.assertRaises(SystemExit):
            self.down()
        self.session("3:55")
        # The services run again and can write, but "up" does not finish.
        with patch.object(clean_account.Account, "verify", side_effect=SystemExit("interrupted")), self.assertRaises(SystemExit):
            self.run_main("up", FIRST)
        self.assertEqual(self.down(), 0)
        self.assertEqual(len(self.rehearsed), 2)

    def test_a_reconstruction_without_time_can_be_destroyed_and_repeated(self):
        self.install()
        self.down()
        self.session("1:05")
        databases = clean_account.Account.databases

        def slow(*args):
            databases(*args)
            self.clock += datetime.timedelta(minutes=40)
        with patch.object(clean_account.Account, "databases", slow), self.assertRaisesRegex(SystemExit, "no time to destroy it"):
            self.run_main("up", FIRST)
        self.assertEqual(self.world.gate[-1], ("pending", False), "the data host is running, and it still waits for the databases")
        self.assertEqual(self.down(), 0)
        self.assertEqual((len(self.rehearsed), self.world.destroyed), (1, 2), "nothing wrote, so the same backup is used")
        self.session("3:55")
        self.assertEqual(self.run_main("up", FIRST), 0)
        self.assertIn("Restored data verified", self.output)
        self.assertEqual([value != "pending" and there for value, there in self.world.gate[-2:]], [False, True])

    def test_the_remains_of_an_interrupted_terraform_are_repaired(self):
        self.install()
        bucket = self.here["buckets"][f"huellamap-tfstate-{FIRST}-us-east-1"]
        stacks = [self.root / name for name in ("platform", "persistent")]
        for folder in stacks:
            folder.mkdir()
        state = self.here["state"]["clean-disposable/qa.tfstate"]
        state.update(lineage="one", serial=4)
        with patch.object(clean_account, "STACK", stacks[0]), patch.object(clean_account, "PERSISTENT_STACK", stacks[1]):
            file = stacks[0] / "errored.tfstate"
            for lineage, serial, message in (("other", 9, "belongs to another environment"), ("one", 5, None), ("one", 3, None)):
                bucket["clean-disposable/qa.tfstate.tflock"] = (json.dumps({"ID": "lock-1", "Who": "me"}).encode(), None)
                file.write_text(json.dumps({**state, "serial": serial, "lineage": lineage, "saved": serial}), encoding="utf-8")
                before = copy.deepcopy(self.here["state"]["clean-disposable/qa.tfstate"])
                with self.subTest(lineage=lineage, serial=serial), patch.object(clean_account.Account, "events", lambda *_: None):
                    if message:
                        with self.assertRaisesRegex(SystemExit, message):
                            self.run_main("events", FIRST, "--set", "outbox=on")
                        self.assertTrue(file.is_file())
                    else:
                        self.run_main("events", FIRST, "--set", "outbox=on")
                        self.assertFalse(file.is_file())
                    found = self.here["state"]["clean-disposable/qa.tfstate"]
                    self.assertEqual(found.get("saved"), 5 if serial == 5 else before.get("saved"))
                    self.assertNotIn("clean-disposable/qa.tfstate.tflock", bucket)

    def test_the_watch_warns_without_aws(self):
        self.install()
        self.session("1:30")
        self.world.valid = False
        with patch.object(clean_account.time, "sleep", lambda _s: setattr(self, "clock", self.clock + datetime.timedelta(minutes=5))):
            calls = self.world.calls
            self.run_main("session", FIRST, "--watch")
        self.assertEqual(self.world.calls, calls)
        order = [self.output.index(text) for text in ("prepare \"down\"", "Start \"down\" within", "start \"down\" NOW", "session has ended")]
        self.assertEqual(order, sorted(order))
        self.assertEqual(self.output.count("\a"), 4)

    def test_estimates_learn_from_real_runs(self):
        rules = clean_account.script("academy_session")
        self.assertEqual(rules.estimate([], "stop", "backup", "destroy"), 40)
        rows = [{"steps": {"backup": value}} for value in (90, 24, 20, 22)]
        self.assertEqual(rules.estimate(rows, "backup"), 30)
        self.assertEqual(rules.estimate([{"steps": {"backup": 0.1}}], "backup"), 10)

    def test_every_resource_type_is_classified(self):
        self.assertFalse(disposable.DISPOSABLE & disposable.PERSISTENT)
        terraform = clean_account.STACK.parents[1]
        used = set(re.findall(r"source\s+= \"../../modules/([a-z0-9-]+)\"", "".join(
            path.read_text(encoding="utf-8") for path in clean_account.STACK.glob("*.tf"))))
        files = [*clean_account.STACK.glob("*.tf"), *(path for name in used for path in (terraform / "modules" / name).glob("*.tf"))]
        types = {found for path in files for found in re.findall(r'^resource "(\w+)"', path.read_text(encoding="utf-8"), re.M)}
        self.assertEqual(types, disposable.DISPOSABLE | disposable.PERSISTENT)


@unittest.skipUnless(shutil.which("terraform"), "Terraform is not installed")
class BastionTeardownTest(unittest.TestCase):
    def test_only_the_exact_disposable_qa_bastion_resources_can_be_destroyed(self):
        endpoint = {
            "address": 'aws_vpc_endpoint.database_bastion_ssm["ssm"]',
            "type": "aws_vpc_endpoint",
            "change": {"actions": ["delete"], "before": {"id": "vpce-test", "vpc_endpoint_type": "Interface"}},
        }
        document = {
            "address": "aws_ssm_document.database_bastion[0]",
            "type": "aws_ssm_document",
            "change": {"actions": ["delete"], "before": {"document_type": "Session"}},
        }
        rows = {"resource_changes": [endpoint, document]}
        self.assertEqual(disposable.check_destroy(rows, FIRST, "qa", {}), [endpoint["address"], document["address"]])
        with self.assertRaises(SystemExit):
            disposable.check_destroy(rows, FIRST, "prod", {})
        with self.assertRaises(SystemExit):
            disposable.check_destroy(rows, FIRST, "qa", {"id": "vpce-test"})
        endpoint["address"] = "module.networking.aws_vpc_endpoint.s3[0]"
        with self.assertRaises(SystemExit):
            disposable.check_destroy(rows, FIRST, "qa", {})


class TerraformStateTest(unittest.TestCase):
    def test_the_real_terraform_separates_the_state(self):
        """Only local files: "terraform state mv" needs neither a provider nor credentials."""
        original = {**DisposableTest.shared_state(None), "terraform_version": "1.10.0", "outputs": {}}
        for row in original["resources"]:
            source = "terraform.io/builtin/terraform" if row["type"] == "terraform_data" else "registry.terraform.io/hashicorp/aws"
            row["provider"] = f'provider["{source}"]'
            row["instances"][0]["schema_version"] = 0
        with tempfile.TemporaryDirectory() as folder:
            def run(*args):
                subprocess.run(["terraform", f"-chdir={folder}", *args], check=True, capture_output=True)
            platform, persistent, moved = disposable.split_state(json.dumps(original).encode(), folder, run)
        self.assertEqual({kind for kind, _ in disposable.content(json.loads(platform))}, {"aws_instance", "aws_lb"})
        self.assertEqual(set(disposable.resources(json.loads(persistent)).values()), {
            "module.networking.aws_vpc.this", 'module.ecr.aws_ecr_repository.this["web"]', "aws_acm_certificate.public[0]",
            "aws_s3_bucket_policy.report_photos[0]", "aws_ebs_volume.data"})
        self.assertEqual(len(moved), 5)

    def test_the_real_terraform_refuses_the_closed_path(self):
        """The workflows without the separation run these commands. None of them may plan, apply or replace the state."""
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "main.tf").write_text('terraform {\n  backend "local" {\n    path = "old.tfstate"\n  }\n}\n'
                                               'resource "terraform_data" "one" {}\n', encoding="utf-8")
            state, saved = Path(folder, "old.tfstate"), Path(folder, "saved.tfstate")

            def run(*args):
                return subprocess.run(["terraform", f"-chdir={folder}", *args], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(run("init", "-input=false").returncode, 0)
            self.assertEqual(run("plan", "-input=false", "-out=early.tfplan").returncode, 0)
            saved.write_text(json.dumps({"version": 4, "terraform_version": "1.10.0", "serial": 9, "lineage": "one", "outputs": {},
                                         "resources": []}), encoding="utf-8")
            state.write_text(json.dumps(clean_account.FENCE), encoding="utf-8")
            before = state.read_bytes()
            for command in (("init", "-input=false", "-reconfigure"), ("plan", "-input=false"), ("plan", "-refresh=false", "-lock=false"),
                            ("apply", "-auto-approve"), ("apply", "early.tfplan"), ("destroy", "-auto-approve"), ("state", "pull"),
                            ("state", "push", "-force", str(saved))):
                with self.subTest(command=command):
                    result = run(*command)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("version 99", re.sub(r"\s+", " ", result.stderr))
                    self.assertEqual(state.read_bytes(), before)


# The inherited tests already run in their own class.
for inherited in [name for name in dir(CleanAccountTest) if name.startswith("test_")]:
    setattr(DisposableTest, inherited, None)


@unittest.skipUnless(os.environ.get("CLEAN_ACCOUNT_TERRAFORM"), "needs an initialized clean-platform stack")
class GeneratedInputTest(unittest.TestCase):
    """Empty state, two accounts, both environments and every stage, against the real Terraform files."""

    def test_every_stage_in_two_accounts(self):
        for environment, account, known, extended in (("qa", FIRST, True, False), ("prod", SECOND, True, False), ("qa", SECOND, False, False),
                                                      ("qa", FIRST, True, True), ("qa", SECOND, False, True)):
            state = {"host": f"{environment}.example.org", "ami_id": "ami-0123456789abcdef0", "academy_lab_role": True, "groq": True,
                     "certificate_arn": f"arn:aws:acm:us-east-1:{account}:certificate/one", "images": {**CONTENT, **EXTENDED}}
            if extended:
                state |= {"integration": dict.fromkeys(clean_account.INTEGRATION, True), "enrichment_groq": True,
                          "scraper_start": "2026-12-28T00:00:00-05:00", "scraper_schedule": None}  # Session 2A leaves these two; they mean nothing now.
            if environment == "qa":
                state["persistent"] = {**PERSISTENT, "ecr_repository_urls": {
                    name: f"{account}.dkr.ecr.us-east-1.amazonaws.com/huellamap/{name}" for name in state["images"]}}
                state["recovery"] = {"database": "huellamap-qa-postgres-one", "volume": "snap-1"}
            header = (clean_account.STACK / f"tests/{'integration' if extended else 'qa'}.tftest.hcl").read_text(encoding="utf-8").split("\nvariables {")[0]
            header = header.split("\noverride_data {")[0]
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
            cases += [("running", {"events": {
                name: extended or name not in ("map_consumer", "external_reports", "organization_batches") for name in clean_account.EVENTS}})]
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
            with self.subTest(environment=environment, known=known, extended=extended):
                output = self.run_test(clean_account.STACK, text, len(cases))
                self.assertEqual(set(re.findall(r"\b[0-9]{12}\b", output)), {account}, "another account appears in the plan")
                if known and not extended:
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
        """The tasks that reuse the containers of another one find them by name, never by their position."""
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
            for name, containers in (("database.tf", "database_containers"), ("identity.tf", "identity_containers")):
                before, task = (stack / name).read_text(encoding="utf-8").split(f"  {containers} = ", 1)
                changed = task.replace(" => [\n", " => reverse([\n", 1).replace("\n  ] }\n", "\n  ]) }\n", 1)
                self.assertEqual(len(changed), len(task) + len("reverse()"))
                (stack / name).write_text(f"{before}  {containers} = {changed}", encoding="utf-8")
            self.run_test(stack, text, cases)


if __name__ == "__main__":
    unittest.main()
