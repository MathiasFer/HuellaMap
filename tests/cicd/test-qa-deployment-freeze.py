"""Offline tests for scripts/qa-deployment-freeze.py with a simulated GitHub."""
import contextlib
import importlib.util
import io
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import disposable  # noqa: E402

spec = importlib.util.spec_from_file_location("freeze", ROOT / "scripts/qa-deployment-freeze.py")
freeze = importlib.util.module_from_spec(spec)
spec.loader.exec_module(freeze)
WORKFLOWS = ROOT / ".github/workflows"


class FreezeTest(unittest.TestCase):
    def setUp(self):
        # As in GitHub on 2026-12-22.
        self.states = {path.name: "active" for path in WORKFLOWS.glob("*.yml")}
        self.states |= dict.fromkeys(("rollback.yml", "deploy-prod.yml", "reusable-deploy.yml", "validate-qa-reports-v3.yml"), "disabled_manually")
        self.before, self.changed, self.code, self.runs, self.deaf = dict(self.states), [], "old", "", False

    def gh(self, *arguments):
        if arguments[0] == "workflow":
            self.changed.append(arguments[1:3])
            if not self.deaf:
                self.states[arguments[2]] = {"disable": "disabled_manually", "enable": "active"}[arguments[1]]
            return ""
        if "/contents/" in arguments[-1]:
            return self.code
        if "/runs?" in arguments[2]:
            return self.runs if "in_progress" in arguments[2] else ""
        return "".join(f".github/workflows/{name}\t{state}\n" for name, state in self.states.items())

    def run_main(self, *arguments):
        output = io.StringIO()
        with patch.object(freeze, "gh", self.gh), patch.object(freeze, "repository", lambda: "owner/one"), contextlib.redirect_stdout(output):
            code = freeze.main(arguments)
        return code, output.getvalue()

    def test_it_changes_only_the_incompatible_workflows(self):
        self.assertEqual(self.run_main("status")[0], 1)
        self.assertIn("not done", self.run_main("on")[1])
        self.assertEqual((self.changed, self.states), ([], self.before), "without --apply nothing changes")
        self.run_main("on", "--apply")
        self.assertEqual({name for name in self.states if self.states[name] != self.before[name]}, set(disposable.THAWED))
        self.assertIn("FROZEN", self.run_main("status")[1])
        self.assertEqual(self.run_main("status")[0], 0)
        self.assertIn("Nothing to change", self.run_main("on", "--apply")[1])
        with self.assertRaisesRegex(SystemExit, "Promote dev to qa"):
            self.run_main("off", "--apply")
        self.code = "clean_account.SEPARATED clean_account.py ready"
        self.run_main("off", "--apply")
        self.assertEqual(self.states, self.before, "Rollback was disabled before, so it stays disabled")

    def test_a_cancelled_migration_can_end_the_freeze(self):
        self.run_main("on", "--apply")
        self.run_main("off", "--apply", "--migration-cancelled")
        self.assertEqual(self.states, self.before)

    def test_it_never_claims_a_freeze_that_did_not_happen(self):
        self.runs = ".github/workflows/deploy-qa.yml\tworkflow_dispatch\thttps://example.org/run\n"
        with self.assertRaisesRegex(SystemExit, "not finished"):
            self.run_main("on", "--apply")
        self.states, self.deaf = dict(self.before), True
        with self.assertRaisesRegex(SystemExit, "did not change"):
            self.run_main("on", "--apply")

    def test_every_gate_must_stay_active(self):
        self.states["qa-candidate.yml"] = "disabled_manually"
        with self.assertRaisesRegex(SystemExit, "gates are not active: qa-candidate.yml"):
            self.run_main("on", "--apply")
        self.assertEqual(self.changed, [])

    def test_the_lists_follow_the_workflows(self):
        """A new workflow that a pull request needs, or that reaches the QA infrastructure, must be classified."""
        for path in WORKFLOWS.glob("*.yml"):
            text = path.read_text(encoding="utf-8")
            if re.search(r"^  pull_request:", text, re.M):
                self.assertIn(path.name, disposable.GATES)
                self.assertNotIn(path.name, disposable.INCOMPATIBLE)
            starts = re.search(r"^  workflow_dispatch:", text, re.M)
            if starts and re.search(r"clean-qa-delivery\.py (stage|prepare)|qa-ecs-terraform-release\.yml", text) and path.name != "deploy-prod.yml":
                self.assertIn(path.name, disposable.INCOMPATIBLE)


if __name__ == "__main__":
    unittest.main()
