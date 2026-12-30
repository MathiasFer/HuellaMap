"""Offline tests for scripts/bootstrap-secrets.py."""
import base64
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import re
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("bootstrap_secrets", ROOT / "scripts/bootstrap-secrets.py")
bootstrap = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bootstrap)
ACCOUNT = "111111111111"


class BootstrapSecretsTest(unittest.TestCase):
    def setUp(self):
        self.store = {}
        self.account = ACCOUNT

    def aws(self, _region, service, operation, *args):
        if operation == "get-caller-identity":
            return {"Account": self.account}
        if operation == "describe-parameters":
            names = json.loads(args[1])[0]["Values"]
            return {"Parameters": [{"Name": name, "Type": self.store[name][0]} for name in names if name in self.store]}
        self.assertEqual((service, operation, args[0]), ("ssm", "put-parameter", "--cli-input-json"))
        payload = json.loads(Path(args[1].removeprefix("file://")).read_text(encoding="ascii"))
        self.assertNotIn("Overwrite", payload)
        self.assertNotIn(payload["Name"], self.store)
        self.store[payload["Name"]] = (payload["Type"], payload["Value"])
        return {"Version": 1}

    def run_main(self, *args, environment="qa"):
        output = io.StringIO()
        with patch.object(bootstrap, "aws", self.aws), contextlib.redirect_stdout(output):
            bootstrap.main(["--environment", environment, "--expected-account", ACCOUNT, *args])
        return output.getvalue()

    def test_reports_without_writing_by_default(self):
        self.assertIn("missing  /huellamap/qa/search/db-password", self.run_main())
        self.assertEqual(self.store, {})

    def test_creates_distinct_secrets_once_and_never_prints_them(self):
        output = self.run_main("--apply")
        values = [value for kind, value in self.store.values() if kind == "SecureString"]
        self.assertEqual(set(self.store), {f"/huellamap/qa/{name}" for name in bootstrap.GENERATED})
        self.assertEqual(len(set(values)), len(bootstrap.GENERATED))
        self.assertTrue(all(re.fullmatch(r"[a-f0-9]{64}", value) for value in values))
        before = dict(self.store)
        output += self.run_main("--apply")
        self.assertEqual(self.store, before)
        self.assertFalse(any(value in output for value in values))

    def test_the_new_services_are_opt_in(self):
        output = self.run_main("--apply", "--integration")
        self.assertEqual(set(self.store), {f"/huellamap/qa/{name}" for name in (*bootstrap.GENERATED, *bootstrap.INTEGRATION)})
        self.assertEqual(len(base64.b64decode(self.store["/huellamap/qa/" + bootstrap.WEBHOOK_KEY][1], validate=True)), 32)
        for name in bootstrap.INTEGRATION_EXTERNAL:
            self.assertIn(f"external /huellamap/qa/{name}", output)

    def test_environments_do_not_share_parameters(self):
        self.run_main("--apply", environment="prod")
        self.assertTrue(all(name.startswith("/huellamap/prod/") for name in self.store))

    def test_restored_n8n_needs_its_original_key(self):
        with self.assertRaises(SystemExit):
            self.run_main("--apply", "--restored-n8n")
        self.assertEqual(self.store, {})
        key = "/huellamap/qa/" + bootstrap.RESTORED_WITH_N8N
        self.store[key] = ("SecureString", "original")
        self.run_main("--apply", "--restored-n8n")
        self.assertEqual(self.store[key][1], "original")

    def test_fails_closed_on_another_account_or_plain_parameter(self):
        self.store["/huellamap/qa/search/db-password"] = ("String", "plain")
        with self.assertRaises(SystemExit):
            self.run_main("--apply")
        self.store.clear()
        self.account = "222222222222"
        with self.assertRaises(SystemExit):
            self.run_main("--apply")
        self.assertEqual(self.store, {})


if __name__ == "__main__":
    unittest.main()
