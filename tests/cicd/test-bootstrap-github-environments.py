"""Offline tests for scripts/bootstrap-github-environments.py."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import re
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("bootstrap_github", ROOT / "scripts/bootstrap-github-environments.py")
bootstrap = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bootstrap)


class BootstrapGithubEnvironmentsTest(unittest.TestCase):
    def setUp(self):
        self.environments, self.branches, self.writes = {}, {}, []

    def gh(self, *args, body=None):
        path = args[-1].split("?")[0]
        if body is not None:
            self.writes.append(path)
            name = path.split("/")[4]
            if path.endswith("deployment-branch-policies"):
                self.branches[name] = [body]
            else:
                rules = [{"type": "required_reviewers", "reviewers": body["reviewers"],
                          "prevent_self_review": body["prevent_self_review"]}] if body["reviewers"] else []
                self.environments[name] = {"name": name, "protection_rules": rules,
                                           "deployment_branch_policy": body["deployment_branch_policy"]}
            return {}
        if path.startswith("users/"):
            return {"id": 7}
        if path.endswith("/environments"):
            return {"environments": list(self.environments.values())}
        name, kind = path.split("/")[4:6]
        if kind == "deployment-branch-policies":
            return {"branch_policies": self.branches[name]}
        return {kind: [{"name": item} for item in bootstrap.ENVIRONMENTS[name][kind]]}

    def run_main(self, *args):
        output = io.StringIO()
        with patch.object(bootstrap, "gh", self.gh), contextlib.redirect_stdout(output):
            code = bootstrap.main(["--repository", "owner/repo", *args])
        return code, output.getvalue()

    def test_reports_without_writing_by_default(self):
        code, output = self.run_main()
        self.assertEqual((code, self.writes), (1, []))
        self.assertIn("prod: does not exist", output)

    def test_creates_protected_environments_once(self):
        with self.assertRaises(SystemExit):
            self.run_main("--apply")
        self.assertEqual(self.writes, [])
        self.assertEqual(self.run_main("--apply", "--reviewer", "someone")[0], 0)
        self.writes.clear()
        self.assertEqual(self.run_main("--apply", "--reviewer", "someone")[0], 0)
        self.assertEqual(self.writes, [])

    def test_weak_protection_is_reported_and_not_changed(self):
        self.run_main("--apply", "--reviewer", "someone")
        self.writes.clear()
        self.environments["prod"]["protection_rules"] = []
        self.branches["qa"] = [{"name": "qa"}, {"name": "dev"}]
        code, output = self.run_main("--apply", "--reviewer", "someone")
        self.assertEqual((code, self.writes), (1, []))
        self.assertIn("prod: needs a reviewer", output)
        self.assertIn("qa: only the qa branch", output)

    def test_protected_apply_downloads_the_exact_plan_into_its_work_directory(self):
        workflow = ROOT / ".github/workflows/qa-ecs-terraform-release.yml"
        jobs = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]
        download = next(step["with"] for step in jobs["apply"]["steps"]
                        if step.get("uses", "").startswith("actions/download-artifact@"))
        self.assertEqual(download["artifact-ids"], "${{ needs.plan.outputs.artifact_id }}")
        self.assertEqual(download["path"], "${{ runner.temp }}/qa-release")
        self.assertIs(download["merge-multiple"], True)

    def test_list_matches_the_workflows(self):
        """Every secret or variable used by a job is declared for its environment."""
        for workflow in (ROOT / ".github/workflows").glob("*.yml"):
            for job in yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"].values():
                name = job.get("environment")
                if name is None or "${{" in name:  # chosen at run time between qa and prod
                    continue
                expected = bootstrap.ENVIRONMENTS[name]
                text = json.dumps(job)
                self.assertLessEqual(set(re.findall(r"secrets\.([A-Z_0-9]+)", text)), set(expected["secrets"]), workflow.name)
                self.assertLessEqual(set(re.findall(r"vars\.([A-Z_0-9]+)", text)),
                                     {*expected["variables"], *bootstrap.OPTIONAL_VARIABLES}, workflow.name)


if __name__ == "__main__":
    unittest.main()
