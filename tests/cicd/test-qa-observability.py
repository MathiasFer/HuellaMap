#!/usr/bin/env python3
"""Prometheus and Grafana in the data host of QA, without AWS: what is sent, and when it refuses."""
import base64
import importlib.util
import io
from pathlib import Path
import sys
import tarfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
SPEC = importlib.util.spec_from_file_location("qa_observability", ROOT / "scripts/qa-observability.py")
tool = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tool)
TEXT = (tool.FOLDER / "prometheus.yml").read_text(encoding="utf-8")
ADDRESSES = {name: f"10.10.1.{number}" for number, name in enumerate(tool.GROUPS, 1)}


class Account:
    names, settings, state = "huellamap-qa", {"qa": {}}, {"host": "qa.example.test"}

    def __init__(self, lifecycle="up", healthy=1):
        self.lifecycle, self.healthy, self.calls = lifecycle, healthy, []

    def preflight(self):
        pass

    def load(self):
        return {"lifecycle": self.lifecycle}

    def aws(self, *args, **_):
        self.calls.append(args[1])
        if args[1] == "describe-target-groups":
            return {"TargetGroups": [{"TargetGroupArn": args[3]}]}
        return {"TargetHealthDescriptions": [{"Target": {"Id": f"10.10.2.{n}"}, "TargetHealth": {"State": "healthy"}} for n in range(self.healthy)]}


class ObservabilityTest(unittest.TestCase):
    def test_every_target_has_an_address_and_the_token_uses_tls(self):
        config = tool.render(TEXT, ADDRESSES, "qa.example.test")
        self.assertNotIn("-service:", config)
        self.assertIn("token_url: https://qa.example.test/auth/realms/huellamap/protocol/openid-connect/token", config)
        self.assertNotIn("token_url: http:", config)
        for address in ADDRESSES.values():
            self.assertIn(address, config)
        self.assertEqual(tool.expected(TEXT), 15)

    def test_the_package_has_no_private_file_and_fits_in_one_command(self):
        data = tool.bundle("config", 15)
        self.assertLess(len(data), 24000)
        names = tarfile.open(fileobj=io.BytesIO(base64.b64decode(data))).getnames()
        self.assertTrue({"compose.yaml", "qa.yaml", "install.sh", "prometheus.yml", "expected"} <= set(names))
        self.assertFalse([name for name in names if "private" in name or name.startswith("/") or ".." in name])
        self.assertEqual(sum(name.startswith("grafana/dashboards/") for name in names), 3)

    def test_it_waits_for_one_healthy_task_of_each_service(self):
        self.assertEqual(set(tool.addresses(Account())), set(tool.GROUPS))
        for healthy in (0, 2):
            with self.assertRaises(SystemExit):
                tool.addresses(Account(healthy=healthy))

    def test_it_refuses_without_qa_or_without_the_flag(self):
        for account in (Account(lifecycle="down"), Account()):
            with mock.patch.object(tool.clean_account, "Account", return_value=account), mock.patch.object(tool, "run") as run, \
                    mock.patch.object(sys, "argv", ["x", "install", "--account", "222222222222"]), self.assertRaises(SystemExit):
                tool.main()
            run.assert_not_called()
            self.assertEqual(account.calls, [])


if __name__ == "__main__":
    unittest.main()
