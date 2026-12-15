"""Offline tests for scripts/run-database-bootstrap.py."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("run_database_bootstrap", ROOT / "scripts/run-database-bootstrap.py")
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)
ACCOUNT = "111111111111"


class RunDatabaseBootstrapTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = self.root / "bootstrap.json"
        self.config.write_text(json.dumps({
            "account": ACCOUNT, "region": "us-east-1", "cluster": "arn:cluster", "security_group": "sg-1",
            "task_definition": "arn:aws:ecs:us-east-1:1:task-definition/db-bootstrap:3", "subnets": ["subnet-1"],
            "transfer_bucket": "restore"}), encoding="utf-8")
        self.dump = self.root / "reports.dump"
        self.dump.write_bytes(b"PGDMP data")
        self.calls, self.exit_code, self.running, self.versioning, self.account = [], 0, [], {}, ACCOUNT
        self.left, self.algorithm = {}, "aws:kms"

    def aws(self, _region, *args, raw=False):
        self.calls.append(args)
        return {
            "get-caller-identity": {"Account": self.account}, "get-bucket-versioning": self.versioning,
            "list-tasks": {"taskArns": self.running}, "run-task": {"tasks": [{"taskArn": "arn:task"}], "failures": []},
            "describe-tasks": {"tasks": [{"lastStatus": "STOPPED", "containers": [
                {"name": "fetch", "exitCode": 0}, {"name": "bootstrap", "exitCode": self.exit_code}]}]},
            "presign": "https://restore.example/reports.dump?X-Amz-Signature=x",
            "get-public-access-block": {"PublicAccessBlockConfiguration": dict.fromkeys("abcd", True)},
            "get-bucket-encryption": {"ServerSideEncryptionConfiguration": {"Rules": [
                {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": self.algorithm}}]}},
            "list-object-versions": self.left, "list-multipart-uploads": {},
        }.get(args[1], "")

    def run_main(self, *args):
        with patch.object(runner, "aws", self.aws):
            runner.main(["--config", str(self.config), "--expected-account", ACCOUNT, *args])

    def operations(self):
        return [call[1] for call in self.calls]

    def test_new_installation_transfers_nothing(self):
        self.run_main()
        self.assertNotIn("cp", self.operations())
        self.assertNotIn("rm", self.operations())

    def test_restore_is_removed_also_after_a_failure(self):
        for self.exit_code in (0, 1):
            self.calls.clear()
            with self.subTest(exit_code=self.exit_code):
                if self.exit_code:
                    with self.assertRaises(SystemExit):
                        self.run_main("--restore", f"reports={self.dump}")
                else:
                    self.run_main("--restore", f"reports={self.dump}")
                uploaded = next(call for call in self.calls if call[1] == "cp")
                removed = next(call for call in self.calls if call[1] == "rm")
                self.assertTrue(uploaded[3].startswith(removed[2]))
                self.assertEqual("stop-task" in self.operations(), bool(self.exit_code))
                self.assertIn("list-object-versions", self.operations())
                request = json.loads(next(call for call in self.calls if call[1] == "run-task")[3])
                dumps = json.loads(request["overrides"]["containerOverrides"][0]["environment"][0]["value"])
                self.assertEqual([dump["name"] for dump in dumps], ["reports"])

    def test_fails_when_the_cleanup_is_not_confirmed(self):
        self.left = {"Versions": [{"Key": "reports.dump"}]}
        with self.assertRaisesRegex(SystemExit, "CLEANUP NOT CONFIRMED"):
            self.run_main("--restore", f"reports={self.dump}")

    def test_refuses_unsafe_requests_before_starting_a_task(self):
        plain = self.root / "encrypted.gpg"
        plain.write_bytes(b"not a dump")
        cases = {"unknown": f"search={self.dump}", "missing": "reports=none.dump", "format": f"reports={plain}"}
        for label, value in cases.items():
            with self.subTest(label), self.assertRaises(SystemExit):
                self.run_main("--restore", value)
        self.versioning = {"Status": "Enabled"}
        with self.assertRaises(SystemExit):
            self.run_main("--restore", f"reports={self.dump}")
        self.versioning, self.algorithm = {}, "AES256"
        with self.assertRaises(SystemExit):
            self.run_main("--restore", f"reports={self.dump}")
        self.running = ["arn:other"]
        with self.assertRaises(SystemExit):
            self.run_main()
        self.running, self.account = [], "222222222222"
        with self.assertRaises(SystemExit):
            self.run_main()
        self.assertNotIn("run-task", self.operations())


if __name__ == "__main__":
    unittest.main()
