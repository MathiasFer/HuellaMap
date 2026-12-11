import contextlib
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "gate1_runner", Path(__file__).resolve().parents[2] / "scripts/run-rds-rehearsal-gate1.py",
)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


class CleanupTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        directory = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        for variable, path in {
            "STATE": directory / "state.json", "ACCOUNTS": directory / "accounts.json",
            "FIXTURE": directory / "fixture.json", "RUNTIME": directory,
        }.items():
            stack.enter_context(patch.object(gate, variable, path))
        self.state = {"before": {"reports_total": "4"}, "fixture": {"report_id": "saved", "test_publisher": "disposable"},
                      "users": {"a": {"username": "test-a"}, "b": {"username": "test-b"}}}
        gate.checkpoint(self.state)
        self.docker = stack.enter_context(patch.object(gate, "docker"))
        self.docker.return_value.returncode = 0
        stack.enter_context(patch.object(gate, "start_keycloak"))
        stack.enter_context(patch.object(gate, "admin_token", return_value="synthetic"))
        self.delete = stack.enter_context(patch.object(gate, "delete_user"))
        self.restore = stack.enter_context(patch.object(gate, "restore_fixture"))
        self.inventory = stack.enter_context(patch.object(gate, "inventory", return_value=self.state["before"]))

    def execute(self):
        gate.cleanup("host", "", "", "", "", "image", self.state)

    def test_delete_failure_retains_state_and_runs_independent_cleanup(self):
        self.delete.side_effect = [SystemExit("failure"), None]
        with self.assertRaisesRegex(SystemExit, "state retained"):
            self.execute()
        self.assertTrue(gate.STATE.exists())
        self.assertEqual(self.delete.call_count, 2)
        self.restore.assert_called_once()
        self.delete.side_effect = None
        self.execute()
        self.assertFalse(gate.STATE.exists())

    def test_restore_failure_preserves_state(self):
        self.restore.side_effect = RuntimeError("failure")
        with self.assertRaisesRegex(SystemExit, "state retained"):
            self.execute()
        self.assertTrue(gate.STATE.exists())

    def test_container_cleanup_failure_preserves_state(self):
        self.docker.return_value.returncode = 1
        self.docker.return_value.stderr = "denied"
        with self.assertRaisesRegex(SystemExit, "state retained"):
            self.execute()
        self.assertTrue(gate.STATE.exists())

    def test_already_deleted_user_is_success(self):
        with patch.object(gate, "http", return_value=(404, "", {})):
            gate.delete_user("synthetic", {"subject": "00000000-0000-0000-0000-000000000001"})

    def test_fixture_inventory_mismatch_preserves_state(self):
        self.inventory.return_value = {"reports_total": "3"}
        with self.assertRaisesRegex(SystemExit, "state retained"):
            self.execute()
        self.assertTrue(gate.STATE.exists())


if __name__ == "__main__":
    unittest.main()
