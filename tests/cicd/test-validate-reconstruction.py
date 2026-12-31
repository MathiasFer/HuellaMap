"""Offline tests for scripts/validate_reconstruction.py: simulated AWS, API and Terraform."""
import base64
import contextlib
import copy
import datetime
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import clean_account  # noqa: E402
import validate_reconstruction as tool  # noqa: E402

ACCOUNT, NOW = "123456789012", datetime.datetime(2026, 1, 2, tzinfo=datetime.timezone.utc)
SECRET = "a-value-that-must-never-be-stored"
try:
    from cryptography import x509
    CRYPTOGRAPHY = hasattr(x509.Certificate, "not_valid_before_utc")
except ImportError:
    CRYPTOGRAPHY = False


def quiet(function, *args):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        result = function(*args)
    return result, output.getvalue()


def capture(label="one", **changes):
    return {"label": label, "time": "2026-01-02T00:00:00+00:00", "account": ACCOUNT, "lifecycle": "up", "release": "qa-1", "digests": {"web": "a"},
            "balance": None, "timings": [], "checks": [], "parameters": {
                "automation/N8N_ENCRYPTION_KEY": "1", clean_account.HOST_READY: "1", "reports-service/ecs/BROKER_CLIENT_P12": "1",
                "kafka/search/key-pem": "1", "kafka/ca-pem": "1", "app/releases/active": "1"},
            "persistent": {"networks": {"vpc-1": "10.0.0.0/16"}, "data volume": {"vol-1": [50]}, "photos": {"a.png": ["e", 3]},
                           "database snapshots": {"one": "available"}}, **changes}


class BudgetTest(unittest.TestCase):
    def test_the_reserve_is_never_spent(self):
        needed = tool.session_cost("A") + tool.session_cost("B") + tool.IDLE["down"] + tool.EMERGENCY
        for balance, expected in ((needed + 0.01, 0), (needed - 0.01, 2), (tool.session_cost("A") + 1.49, 1)):
            code, text = quiet(tool.budget, balance, "A")
            self.assertEqual(code, expected, text)
        self.assertEqual(quiet(tool.budget, tool.session_cost("B") + 1.49, "B")[0], 1)
        self.assertEqual(quiet(tool.budget, tool.session_cost("B") + 1.51, "B")[0], 0)
        self.assertEqual(quiet(tool.budget, tool.session_cost("B") + 1.51, "B", 1.0)[0], 1, "waiting also costs money")

    def test_both_sessions_fit_in_a_lab(self):
        for name, steps in tool.SESSIONS.items():
            self.assertLessEqual(sum(steps.values()), 240 - 10 - 10, name)


class CompareTest(unittest.TestCase):
    def problems(self, **changes):
        return tool.compare(capture(), capture("two", **changes))[0]

    def test_only_the_classified_secrets_may_change(self):
        before = capture()
        for name in before["parameters"]:
            problems = self.problems(parameters={**before["parameters"], name: "2"})
            allowed = name in tool.REGENERATED or name == "kafka/search/key-pem"
            self.assertEqual(problems, [] if allowed else [f"secret {name} changed and must not"], name)
            missing = {key: value for key, value in before["parameters"].items() if key != name}
            self.assertEqual(self.problems(parameters=missing), [f"secret {name} disappeared"], "also the regenerated ones must exist")
        self.assertIn("nobody classified it", self.problems(parameters={**before["parameters"], "other": "1"})[0])

    def test_the_regenerated_secrets_are_the_ones_that_the_hosts_write(self):
        broker = {f"reports-service/ecs/BROKER_{name}" for name in ("SERVER_CA", "RENEWAL_CA")}
        self.assertEqual(set(tool.REGENERATED), {clean_account.HOST_READY, *clean_account.BROKER_PARAMETERS} - broker)
        self.assertEqual({name for name in clean_account.DATA_PARAMETERS if not tool.RENEWABLE.match(name)},
                         {"kafka/ca-pem", "search/elasticsearch-ca-pem", "automation/N8N_WEBHOOK_CA_PEM"})

    def test_nothing_may_disappear_and_data_may_grow(self):
        before = capture()["persistent"]
        for kind, rows in before.items():
            self.assertIn("disappeared", self.problems(persistent={**before, kind: {}})[0])
            self.assertIn("changed", self.problems(persistent={**before, kind: dict.fromkeys(rows, "other")})[0])
            grown = self.problems(persistent={**before, kind: {**rows, "new": "x"}})
            # A second network or data volume is what an older workflow would create.
            self.assertEqual(bool(grown), kind in ("networks", "data volume"), kind)
        self.assertEqual(self.problems(digests={"web": "b"}), ["The digests changed"])
        self.assertEqual(self.problems(account="1"), ["The captures belong to different accounts"])
        self.assertIn("services: down", self.problems(checks=[{"name": "services", "passed": False, "detail": "down"}])[0])

    def test_only_the_first_backup_may_create_its_bucket(self):
        """Session 1 in the new account: the first "down" creates the bucket of the backups, and the comparison said NO-GO."""
        own, old = f"huellamap-backups-qa-{ACCOUNT}", {"huellamap-photos-qa": "x"}

        def result(added, backup=(None, "20260102T000000Z"), before=old):
            one, two = capture(backup=backup[0]), capture("two", backup=backup[1])
            one["persistent"]["buckets"], two["persistent"]["buckets"] = before, {**before, **dict.fromkeys(added, "y")}
            return tool.compare(one, two)
        problems, notes = result([own])
        self.assertEqual(problems, [])
        self.assertIn("created by the first backup, 20260102T000000Z", " ".join(notes), "it is reported, not hidden")
        self.assertEqual(result(["other"])[0], ["buckets: there are new ones, other"])
        self.assertEqual(result([own, "other"])[0], ["buckets: there are new ones, other"])
        self.assertIn("there are new ones", result(["huellamap-backups-qa-999999999999"])[0][0], "the one of another account")
        self.assertIn("there are new ones", result([own], (None, None))[0][0], "without a verified backup")
        self.assertIn("there are new ones", result([own], ("20260101T000000Z", "20260102T000000Z"))[0][0], "it already had backups")
        self.assertIn("disappeared", tool.compare(
            {**capture(), "persistent": {"buckets": {own: "y"}}}, {**capture("two"), "persistent": {"buckets": {}}})[0][0])
        self.assertIn("changed", tool.compare({**capture(), "persistent": {"buckets": {own: "y"}}},
                                              {**capture("two"), "persistent": {"buckets": {own: "z"}}})[0][0])

    def test_only_the_configuration_of_the_destroyed_host_may_leave_the_photos(self):
        """Session 2A: the comparison said NO-GO for the file that Terraform deletes with the data host."""
        def result(name, lifecycle="down"):
            one, two = capture(), capture("two", lifecycle=lifecycle)
            one["persistent"], two["persistent"] = {"photos": {name: "x", "report-images/a": "y"}}, {"photos": {"report-images/a": "y"}}
            return tool.compare(one, two)
        own = "platform/data-host-d8cc9cc98568.json.gz"
        problems, notes = result(own)
        self.assertEqual(problems, [])
        self.assertIn("it is configuration, not a photo", " ".join(notes), "it is reported, not hidden")
        self.assertEqual(result(own, "up")[0], [f"photos: {own} disappeared"], "a running host needs it")
        for name in ("report-images/b", "platform/other.json.gz", "report-images/" + own, own + ".jpg"):
            self.assertEqual(result(name)[0], [f"photos: {name} disappeared"])

    def test_the_summary_never_hides_a_failure_or_a_pending_criterion(self):
        with tempfile.TemporaryDirectory() as folder:
            rows = [capture("a", balance=8.0, lifecycle="down"),
                    capture("b", balance=7.7, lifecycle="down", time="2026-01-03T00:00:00+00:00", timings=[
                        {"operation": "up", "finished": "2026-01-02T01:00:00+00:00", "minutes": 31, "steps": {"identity": 5}},
                        {"operation": "down", "finished": "2026-01-02T02:00:00+00:00", "minutes": 29.5, "steps": {}}]),
                    capture("c", time="2026-01-03T01:00:00+00:00", digests={}, checks=[{"name": "DNS", "passed": False, "detail": ""}])]
            for row in rows:
                Path(folder, f"capture-{row['label']}.json").write_text(json.dumps(row), encoding="utf-8")
            text = tool.summary(folder)
        self.assertRegex(text, r"up \| 2026-01-02T01:00 \| 31 \| 30 \| NOT met \| identity 5")
        self.assertRegex(text, r"down \| 2026-01-02T02:00 \| 29.5 \| 30 \| met")
        self.assertIn("0.30 USD per day", text)
        self.assertIn("FAIL: DNS", text)
        self.assertIn("The digests changed", text)
        self.assertRegex(text, "Pending.*bastion.*university.*rollback")

    def test_the_revised_targets_do_not_change_earlier_results(self):
        """up 3 took 40.0 minutes and down 3 took 31.5 before the revision: both stay NOT met."""
        before, after = "2026-12-25T00:43:00+00:00", "2026-12-26T00:00:00+00:00"
        self.assertEqual([tool.target(name, before) for name in ("up", "down")], [30, 30])
        self.assertEqual([tool.target(name, after) for name in ("up", "down")], [45, 35])
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "capture-a.json").write_text(json.dumps(capture("a", timings=[
                {"operation": name, "finished": finished, "minutes": minutes, "steps": {}}
                for name, finished, minutes in (("up", before, 40.0), ("down", before, 31.5), ("up", after, 45.1), ("down", after, 35))])), encoding="utf-8")
            text = tool.summary(folder)
        self.assertRegex(text, r"up \| 2026-12-25T00:43 \| 40.0 \| 30 \| NOT met")
        self.assertRegex(text, r"down \| 2026-12-25T00:43 \| 31.5 \| 30 \| NOT met")
        self.assertRegex(text, r"up \| 2026-12-26T00:00 \| 45.1 \| 45 \| NOT met")
        self.assertRegex(text, r"down \| 2026-12-26T00:00 \| 35 \| 35 \| met")


SEALED = {name: f"sha256:{number}" for number, name in enumerate((*clean_account.SERVICES, "web"))}


def sealed():
    rows = [{"name": name, "digest": digest} for name, digest in SEALED.items()]
    return {"release_id": "qa-sealed", "source_commit": "sealed-commit", "services": rows[:2], "projections": rows[2:4], "web": rows[4]}


class Aws:
    """QA in one of its states. It accepts nothing that changes AWS."""

    def __init__(self, lifecycle):
        self.up, self.calls, self.failure, self.extra, self.count, self.repositories = lifecycle == "up", [], {}, {}, 5, []
        self.parameters = {clean_account.HOST_READY: "i-1", "automation/N8N_ENCRYPTION_KEY": SECRET}

    def __call__(self, *args, **_options):
        service, operation = args[:2]
        assert re.match(r"(describe|list|get|head)-", operation) or operation == "send-command", f"{operation} is not read only"
        self.calls.append(operation)
        if operation in self.failure:
            return self.failure[operation]
        up = self.up
        if operation == "describe-repositories":
            self.repositories = list(args[args.index("--repository-names") + 1:])
        rows = {
            "describe-vpcs": {"Vpcs": [{"VpcId": "vpc-1", "CidrBlock": "10", "IsDefault": False}, {"VpcId": "vpc-0", "CidrBlock": "1", "IsDefault": True}]},
            "describe-subnets": {"Subnets": []},
            "describe-volumes": {"Volumes": [{"VolumeId": "vol-1", "Size": 50, "VolumeType": "gp3", "Encrypted": True, "AvailabilityZone": "a",
                                              "CreateTime": "x", "Tags": [{"Key": "Name", "Value": "huellamap-qa-data"}]}]},
            "describe-repositories": {"repositories": []}, "list-images": {"imageIds": [{"imageDigest": "sha256:1"}]},
            "list-certificates": {"CertificateSummaryList": []}, "list-buckets": {"Buckets": []},
            "describe-db-snapshots": {"DBSnapshots": []}, "describe-snapshots": {"Snapshots": []},
            "list-objects-v2": {"Contents": [{"Key": "a.png", "ETag": "e", "Size": 3}]},
            "describe-load-balancers": {"LoadBalancers": [{"LoadBalancerName": f"huellamap-qa-{n}", "LoadBalancerArn": f"lb{n}"} for n in range(3 * up)]},
            "describe-db-instances": {"DBInstances": [{"DBInstanceIdentifier": "huellamap-qa-postgres", "DBInstanceStatus": "available"}] * up},
            "describe-instances": {"Reservations": [{"Instances": [{"InstanceId": "i-1", "State": {"Name": "running"}}]}] * up},
            "list-clusters": {"clusterArns": []}, "describe-nat-gateways": {"NatGateways": []}, "describe-addresses": {"Addresses": []},
            "describe-network-interfaces": {"NetworkInterfaces": [{"Association": {"PublicIp": "1"}}] * up},
            "get-parameters-by-path": {"Parameters": [{"Name": f"/huellamap/qa/{name}", "Value": value} for name, value in self.parameters.items()]},
            "list-services": {"serviceArns": [f"s{n}" for n in range(2 if "identity-fargate" in " ".join(args) else self.count - 2)]},
            "describe-services": {"services": [{"serviceName": name, "desiredCount": 1, "runningCount": 1, "deployments": [{}]}
                                               for name in args[args.index("--services") + 1:]] if "--services" in args else []},
            "describe-target-groups": {"TargetGroups": [{"TargetGroupName": "g", "TargetGroupArn": "g"}]},
            "describe-target-health": {"TargetHealthDescriptions": [{"TargetHealth": {"State": "healthy"}}]},
            "send-command": {"Command": {"CommandId": "c"}},
            "get-command-invocation": {"Status": "Success", "StandardOutputContent": "PASS one\nPASS two\n"},
        }
        return {**rows, **self.extra}[operation]

    def test_the_id_of_the_first_disposable_host_is_expected(self):
        before, after = capture(), capture("two")
        del before["parameters"][clean_account.HOST_READY]
        problems, notes = tool.compare(before, after)
        self.assertEqual(problems, [])
        self.assertIn("was created", " ".join(notes))
        del before["parameters"]["reports-service/ecs/BROKER_CLIENT_P12"]
        self.assertIn("BROKER_CLIENT_P12 is new", " ".join(tool.compare(before, after)[0]), "no other secret may appear")
        after["parameters"]["unknown"] = "1"
        self.assertIn("nobody classified it", " ".join(tool.compare(before, after)[0]))


class CaptureTest(unittest.TestCase):
    def capture(self, lifecycle, prepare=lambda aws, account: None):
        account, aws = clean_account.Account("qa", ACCOUNT), Aws(lifecycle)
        account.aws = aws
        account.state = {"lifecycle": lifecycle, "release": "sealed-commit", "images": {**SEALED, "storage-renewer": "sha256:r"}, "host": "map.example.org", "recovery": {"stamp": "s", "verified": True},
                         "persistent": {"data_volume_id": "vol-1"}}
        account.check_images = account.init = lambda *_: None
        account.fenced, account.sealed = lambda: True, sealed
        account.outputs = lambda *_: {"gateway_public_alb_dns_name": "balancer"}
        prepare(aws, account)
        tls = {"status": "ok", "daysRemaining": 90, "tlsVersion": "TLSv1.3"}
        original = clean_account.script

        def script(name):
            module = original(name)
            if name == "check-tls-expiry":
                module.inspect = lambda *_: tls
            return module
        with patch.object(tool, "certificate_problems", lambda *_: []), patch.object(tool.time, "sleep", lambda _s: None), \
                patch.object(clean_account, "resolve", lambda _name: {"192.0.2.1"}), patch.object(clean_account, "script", script):
            record, self.output = quiet(tool.Capture(account).run, "one", "a long passphrase for tests")
        self.assertNotIn(SECRET, json.dumps(record) + self.output)
        return {row["name"]: row["passed"] for row in record["checks"]}, record

    def test_a_running_environment(self):
        checks, record = self.capture("up")
        self.assertEqual(len(checks), 7)
        self.assertTrue(all(checks.values()), self.output)
        self.assertEqual(list(record["persistent"]["networks"]), ["vpc-1"])
        for name, broken in {
                "services and images": ("describe-services", {"services": [{"serviceName": "one", "desiredCount": 1, "runningCount": 0, "deployments": [{}]}]}),
                "load balancers and storage broker": ("describe-target-health", {"TargetHealthDescriptions": [{"TargetHealth": {"State": "unhealthy"}}]}),
                "Kafka, Elasticsearch and n8n": ("get-command-invocation", {"Status": "Failed", "StandardOutputContent": "PASS one\n",
                                                                           "StandardErrorContent": "ERROR: search reads: x\n"})}.items():
            checks, _ = self.capture("up", lambda aws, _account, broken=broken: aws.extra.__setitem__(*broken))
            self.assertEqual([key for key, passed in checks.items() if not passed], [name])
        checks, _ = self.capture("up", lambda _aws, account: account.state["recovery"].update(verified=False))
        self.assertFalse(checks["restored data"])

    def test_the_nine_services_are_all_checked(self):
        def nine(count):
            def prepare(aws, account):
                self.aws, aws.count = aws, count
                account.state["integration"] = dict.fromkeys(clean_account.INTEGRATION, True)
            return prepare
        # Map, Organization, Enrichment and Deduplication. The Scraper is a task that stops.
        checks, record = self.capture("up", nine(9))
        self.assertTrue(checks["services and images"], self.output)
        self.assertIn("the 9 ECS services", self.output)
        for name in clean_account.INTEGRATION:
            self.assertIn(f"huellamap/{name}-service", self.aws.repositories)
            self.assertIn(f"huellamap/{name}-service@sha256:1", record["persistent"]["images"])
        for count in (5, 8, 10):
            checks, _ = self.capture("up", nine(count))
            self.assertFalse(checks["services and images"])
            self.assertIn(f"Expected 9 ECS services and found {count}", self.output)

    def test_a_replaced_task_is_waited_for_but_never_accepted(self):
        """After "up" 3 the old Analytics task was still draining. The capture failed, and nobody saw it end."""
        name = "load balancers and storage broker"

        def answers(*sequence):
            left = list(sequence)

            def prepare(aws, _account):
                original = type(aws).__call__

                class Changing(type(aws)):
                    def __call__(self, *args, **options):
                        if args[1] == "describe-target-health":
                            states = left.pop(0) if len(left) > 1 else left[0]
                            return {"TargetHealthDescriptions": [{"TargetHealth": {"State": state}} for state in states]}
                        return original(self, *args, **options)
                aws.__class__ = Changing
            return prepare
        clock = iter(range(0, 10 ** 6, 20))
        with patch.object(tool.time, "monotonic", lambda: next(clock)):
            checks, record = self.capture("up", answers(["draining", "healthy"], ["healthy"]))
            self.assertTrue(checks[name], self.output)
            self.assertIn("Waited", next(row["detail"] for row in record["checks"] if row["name"] == name))
            checks, _ = self.capture("up", answers(["draining", "healthy"]))
            self.assertFalse(checks[name])
            self.assertIn("Still draining after 8 minutes", self.output)
        # Nothing else is waited for: no healthy target, or a broken one next to a healthy one.
        for states in (["draining"], ["unhealthy", "healthy"], ["initial", "healthy"], []):
            checks, _ = self.capture("up", answers(states))
            self.assertFalse(checks[name], states)
            self.assertNotIn("Still draining", self.output)

    def test_installing_the_sealed_release_is_not_a_change(self):
        """The workflows do not write the progress file, so before the first "up" it can name the images of an older release."""
        old = {**dict.fromkeys(SEALED, "sha256:" + "0" * 64), "storage-renewer": "sha256:r"}

        def older(_aws, account):
            account.state.update(images=old, release="an-older-commit")
        before = self.capture("starting", older)[1]
        checks, after = self.capture("up")
        self.assertTrue(checks["services and images"], self.output)
        self.assertEqual(tool.compare(before, after), ([], []))
        # The protection stays: running images that are not the sealed ones, or another sealed release.
        checks, _ = self.capture("up", older)
        self.assertFalse(checks["services and images"])
        self.assertIn("sealed", self.output)

        def other(_aws, account):
            manifest = account.sealed()
            manifest["web"]["digest"] = "sha256:" + "9" * 64
            account.sealed = lambda: manifest
        self.assertIn("The digests changed", tool.compare(before, self.capture("down", other)[1])[0])

    def test_stopped_is_not_destroyed(self):
        checks, _ = self.capture("down")
        self.assertEqual(checks, {"old state path": True, "destroyed, not stopped": True})
        stopped = {
            "describe-instances": {"Reservations": [{"Instances": [{"InstanceId": "i-9", "State": {"Name": "stopped"}}]}]},
            "describe-db-instances": {"DBInstances": [{"DBInstanceIdentifier": "huellamap-qa-postgres", "DBInstanceStatus": "stopped"}]},
            "describe-load-balancers": {"LoadBalancers": [{"LoadBalancerName": "forgotten"}]},
            "describe-addresses": {"Addresses": [{"PublicIp": "192.0.2.9"}]},
            "describe-volumes": {"Volumes": [{"VolumeId": name, "Size": 8, "VolumeType": "gp3", "Encrypted": True, "AvailabilityZone": "a",
                                              "CreateTime": "x"} for name in ("vol-1", "vol-of-a-host")]}}
        for operation, answer in stopped.items():
            checks, _ = self.capture("down", lambda aws, _account, row=(operation, answer): aws.extra.__setitem__(*row))
            self.assertFalse(checks["destroyed, not stopped"], operation)

    def test_an_open_state_path_is_reported(self):
        def opened(_aws, account):
            account.fenced = lambda: False
        self.assertFalse(self.capture("down", opened)[0]["old state path"])


@unittest.skipUnless(CRYPTOGRAPHY, "needs a recent cryptography package")
class CertificateTest(unittest.TestCase):
    def setUp(self):
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.serialization import pkcs12
        from cryptography.x509.oid import NameOID

        def issue(issuer=None, days=90):
            key = ec.generate_private_key(ec.SECP256R1())
            name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "one")])
            certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                           .serial_number(x509.random_serial_number()).not_valid_before(NOW - datetime.timedelta(days=100))
                           .not_valid_after(NOW + datetime.timedelta(days=days)).sign(issuer or key, hashes.SHA256()))
            return key, certificate

        def pem(item):
            return (item.public_bytes(serialization.Encoding.PEM) if isinstance(item, x509.Certificate) else item.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())).decode()

        def identity(key, certificate):
            return base64.b64encode(pkcs12.serialize_key_and_certificates(
                b"one", key, certificate, None, serialization.BestAvailableEncryption(b"password"))).decode()
        self.issue, self.pem, self.identity = issue, pem, identity
        self.ca = issue()
        self.values = {clean_account.HOST_READY: "i-1\n", "kafka/ca-pem": pem(self.ca[1]), "reports-service/ecs/BROKER_SERVER_CA": pem(self.ca[1]),
                       "reports-service/ecs/BROKER_STORE_PASSWORD": "password", "reports-service/ecs/BROKER_CLIENT_P12": identity(*issue(self.ca[0]))}
        for name in ("reports", "search", "analytics"):
            key, certificate = issue(self.ca[0])
            self.values |= {f"kafka/{name}/certificate-pem": pem(certificate), f"kafka/{name}/key-pem": pem(key)}

    def problems(self, **changes):
        return tool.certificate_problems({**self.values, **changes}, "i-1", NOW)

    def test_regenerated_values_must_work(self):
        self.assertEqual(self.problems(), [])
        broker = "reports-service/ecs/BROKER_"
        cases = {
            "not the current data host": {clean_account.HOST_READY: "i-0"},
            "not issued by the CA": {broker + "CLIENT_P12": self.identity(*self.issue())},
            "not valid now": {broker + "CLIENT_P12": self.identity(*self.issue(self.ca[0], days=-1))},
            "key does not belong": {"kafka/search/key-pem": self.pem(self.issue()[0])},
            "cannot be read": {broker + "STORE_PASSWORD": SECRET},
        }
        for message, change in cases.items():
            problems = " ".join(self.problems(**change))
            self.assertRegex(problems, message)
            self.assertNotIn(SECRET, problems)
        self.values.pop("kafka/ca-pem")
        self.assertIn("does not exist", self.problems()[0])


class ReportTest(unittest.TestCase):
    """The API keeps one report. Each test breaks one thing between both cycles."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.file, self.stored, self.image = Path(temp.name) / "report.json", None, None
        self.report = tool.Report("https://map.example.org", self.file, self)
        self.report.signed_in = lambda action: action("token")

    def multipart_report(self, report, image):
        self.image, self.found = image, [{"id": "r1"}]
        self.stored = {**report, "id": "r1", "images": [{"id": "p1"}], "updatedAt": "1"}
        return b"", ""

    def request(self, address, method="GET", *_args, **_options):
        return (201, json.dumps(self.stored).encode(), {}) if method == "POST" else (200, self.image, {})

    def json_request(self, address, **_options):
        return (200, {"items": self.found}) if "/search/" in address else (200, copy.deepcopy(self.stored))

    def assert_status(self, actual, expected, *_args):
        assert actual == expected

    def test_the_report_of_the_first_cycle_must_survive(self):
        quiet(self.report.create)
        with self.assertRaisesRegex(SystemExit, "must check that one"):
            self.report.create()
        self.assertIn("same bytes", quiet(self.report.check, True)[1])
        image, stored = self.image, copy.deepcopy(self.stored)
        self.image = image[:-1]
        with self.assertRaisesRegex(SystemExit, "photograph is not the original"):
            self.report.check(False)
        self.image, self.stored = image, {**stored, "description": "other"}
        with self.assertRaisesRegex(SystemExit, "changed: description"):
            self.report.check(False)
        self.stored, self.found = stored, []
        with patch.object(tool.time, "sleep"), self.assertRaisesRegex(SystemExit, "Search does not return"), contextlib.redirect_stdout(io.StringIO()):
            self.report.check(True, wait=0)

    def test_an_unfinished_creation_proves_nothing(self):
        self.file.write_text(json.dumps({"id": "r1", "image": "p1"}), encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, "proves nothing"):
            self.report.check(False)
        with self.assertRaisesRegex(SystemExit, "HTTPS"):
            tool.Report("http://map.example.org", self.file, self)
        self.assertNotEqual(tool.photograph("a"), tool.photograph("b"))


class ReasonTest(unittest.TestCase):
    def row(self, old, new, kind="aws_ecs_task_definition"):
        return {"address": "one", "type": kind, "change": {"actions": ["create", "delete"], "before": old, "after": new}}

    def test_a_task_definition_says_what_replaces_it(self):
        def task(digest, **extra):
            return {"container_definitions": json.dumps([{"name": "web", "image": "r/web@sha256:" + digest * 64, **extra}])}
        reason = tool.disposable.reason
        self.assertEqual(reason(self.row(task("a", mountPoints=[]), task("b"))), f": web image {'a' * 12} -> {'b' * 12}")
        text = reason(self.row(task("a"), task("a", environment=[{"name": "ONE", "value": SECRET}])))
        self.assertEqual(text, ": web environment", "the field, never its value")
        self.assertIn("only known when", reason(self.row(task("a"), {})))
        row = self.row(task("a"), {**task("b"), "ipc_mode": ""})
        row["change"]["replace_paths"] = [["container_definitions"], ["cpu"]]
        self.assertEqual(reason(row), f": web image {'a' * 12} -> {'b' * 12}; cpu", "only what forces the replacement")

    def test_only_a_real_port_change_is_reported(self):
        def task(network="awsvpc", **mapping):
            return {"network_mode": network, "container_definitions": json.dumps([{"name": "web", "image": "one", "portMappings": [mapping]}])}
        written, reason = task(containerPort=8080, protocol="tcp"), tool.disposable.reason
        self.assertEqual(reason(self.row(task(containerPort=8080, hostPort=8080, protocol="tcp"), written)), ": nothing visible")
        for other in ({"containerPort": 8081, "hostPort": 8081, "protocol": "tcp"}, {"containerPort": 8080, "hostPort": 9090, "protocol": "tcp"},
                      {"containerPort": 8080, "hostPort": 8080, "protocol": "udp"}, {"containerPort": 8080, "name": "http"}):
            self.assertIn("web PORTS", reason(self.row(task(**other), written)), other)
        # Outside awsvpc a missing host port is a random one.
        self.assertIn("web PORTS", reason(self.row(task("bridge", containerPort=8080, hostPort=8080), task("bridge", containerPort=8080))))

    def test_only_the_protection_of_the_database_may_change(self):
        def plan(actions=("update",), address="db", **after):
            row = self.row({"deletion_protection": True, "engine_version": "16"}, after, "aws_db_instance")
            return {"resource_changes": [{**row, "address": address, "change": {**row["change"], "actions": list(actions)}}]}
        check = tool.disposable.check_database_release
        self.assertEqual(check(plan(deletion_protection=False, skip_final_snapshot=True), "db"), {"deletion_protection", "skip_final_snapshot"})
        self.assertEqual(check({}, "db"), set())
        for wrong in (plan(engine_version="17"), plan(("delete", "create")), plan(address="other")):
            with self.assertRaisesRegex(SystemExit, "Unexpected change before the teardown"):
                check(wrong, "db")


class RehearsalTest(unittest.TestCase):
    def test_nothing_real_reaches_terraform_and_nothing_stays(self):
        class Vault:
            read = staticmethod(lambda _name: SECRET.encode())
        seen = {}

        def steps(this):
            seen.update(folder=this.folder, environment=this.environment)
            (this.folder / "decrypted.tfstate").write_text(SECRET, encoding="utf-8")
            request = urllib.request.Request(this.environment["AWS_ENDPOINT_URL"], data=b"Action=GetCallerIdentity")
            seen["identity"] = urllib.request.urlopen(request).read().decode()
            raise SystemExit("terraform plan failed")
        real = {"AWS_PROFILE": "real", "AWS_ACCESS_KEY_ID": "AKIAREAL", "AWS_SESSION_TOKEN": "real", "HUELLAMAP_BACKUP_PASSPHRASE": "real", "TF_LOG": "TRACE"}
        tool.FakeAws.account = ACCOUNT
        # Each rehearsal deletes the folders of the interrupted ones, so this one must not meet a real one.
        with patch.dict(os.environ, real), patch.object(tool.Rehearsal, "PREFIX", f"huellamap-test-{os.getpid()}-"), \
                patch.object(tool.Rehearsal, "steps", steps), self.assertRaisesRegex(SystemExit, "plan failed"):
            quiet(tool.Rehearsal(Vault, ACCOUNT).run)
        self.assertFalse(seen["folder"].exists(), "also after a failure")
        environment = seen["environment"]
        self.assertFalse({"AWS_PROFILE", "AWS_SESSION_TOKEN", "HUELLAMAP_BACKUP_PASSPHRASE", "TF_LOG"} & set(environment))
        self.assertEqual(environment["AWS_ACCESS_KEY_ID"], "offline")
        self.assertTrue(environment["AWS_ENDPOINT_URL"].startswith("http://127.0.0.1:"))
        self.assertIn(ACCOUNT, seen["identity"])

    def test_an_error_never_quotes_the_state(self):
        rehearsal = tool.Rehearsal(None, ACCOUNT)
        rehearsal.environment = {}
        error = f"\x1b[31mError: Invalid value\x1b[0m\n\n  on main.tf line 7, in resource:\n  password is {SECRET}\n".encode()
        with patch.object(subprocess, "run", lambda *_args, **_options: subprocess.CompletedProcess([], 1, b"", error)):
            with self.assertRaises(SystemExit) as raised:
                rehearsal.terraform("x", "plan")
        self.assertEqual(str(raised.exception), "terraform plan failed: Invalid value (main.tf line 7)")


if __name__ == "__main__":
    unittest.main()
