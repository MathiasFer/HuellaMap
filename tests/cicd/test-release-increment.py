"""Offline tests for release/prod-* increments: content identity, coverage and the four gates."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


increment, affected, evidence = load("release-increment"), load("affected-components"), load("release-evidence")


class IncrementTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        self.root = Path(temp.name)
        os.chdir(self.root)
        self.git("init", "-q", "-b", "prod")
        self.prod = self.commit({"README.md": "old", "legacy.txt": "x"})
        self.git("checkout", "-q", "-b", "qa")
        self.qa = self.commit({"README.md": "new", "a.sh": "a", "b.txt": "b"}, remove=["legacy.txt"])

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                        "-c", "core.autocrlf=false", *args], text=True).strip()

    def commit(self, files, remove=(), executable=()):
        for path, text in files.items():
            self.touch(path, text)
        for path in remove:
            Path(path).unlink()
        self.git("add", "-A")
        for path in executable:
            self.git("update-index", "--chmod=+x", path)
        self.git("commit", "-q", "--allow-empty", "-m", "c")
        return self.git("rev-parse", "HEAD")

    def touch(self, path, text="x"):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(text.encode())

    def check(self, *args, **kwargs):
        self.git("checkout", "-q", "-f", self.prod)
        return increment.check(self.prod, self.commit(*args, **kwargs), "qa")

    def test_accepts_slices_and_deletions_already_in_qa(self):
        self.assertEqual(self.check({"a.sh": "a"}), 1)
        self.assertEqual(self.check({"README.md": "new", "b.txt": "b"}, remove=["legacy.txt"]), 3)

    def test_rejects_anything_that_is_not_qa_content(self):
        for label, args, kwargs in (
            ("edited", ({"a.sh": "changed"},), {}), ("unknown", ({"c.txt": "c"},), {}),
            ("mode", ({"a.sh": "a"},), {"executable": ["a.sh"]}),
            ("deleted but still in qa", ({},), {"remove": ["README.md"]}), ("empty", ({},), {}),
        ):
            with self.subTest(label), self.assertRaises(ValueError):
                self.check(*args, **kwargs)

    def test_coverage_never_reports_an_absent_or_partial_component_as_tested(self):
        self.touch("services/identity-service/Dockerfile")
        self.touch("services/reports-service/pom.xml")
        text = increment.coverage(self.root)
        self.assertIn("- Load: Identity\n", text)
        self.assertIn("- Incomplete, unit tests only: reports-service", text)
        self.assertIn("not covered: search-service, analytics-service, web", text)
        for service in ("reports", "search", "analytics"):
            self.touch(f"services/{service}-service/Dockerfile")
        text = increment.coverage(self.root)
        self.assertIn("- Load: Identity, Reports, Analytics\n", text)
        self.assertIn("- End-to-End: Identity login, Reports lifecycle, Search read\n", text)
        self.touch("frontend/index.html")
        self.assertIn("Search, Analytics and web flows", increment.coverage(self.root))

    def test_ci_drops_only_components_missing_from_the_tree(self):
        self.touch("services/identity-service/Dockerfile")
        selected = affected.affected([".github/workflows/ci.yml"])
        self.assertEqual(affected.testable(selected, self.root), {"identity-service"})
        absent = {service for service in affected.NEW_SERVICES
                  if not (ROOT / "services" / service / "Dockerfile").is_file()}
        self.assertEqual(affected.testable(selected, ROOT), selected - absent)
        self.assertIn("scraper-service", affected.testable(selected, ROOT))

    def test_every_category_must_pass_in_the_increment_run(self):
        prefix = "Increment tests / "
        jobs = [{"name": prefix + name, "status": "completed", "conclusion": "success", "run_attempt": 1}
                for name in evidence.CATEGORY_JOBS.values()]
        self.assertEqual(set(evidence.CATEGORY_JOBS), {"unit", "functional", "load", "e2e"})
        for index, category in enumerate(evidence.CATEGORY_JOBS):
            evidence.verify_jobs([{"jobs": jobs}], "1", category, prefix)
            for change in ({"conclusion": "skipped"}, {"conclusion": "failure"}, {"status": "in_progress"}, {"run_attempt": 2}):
                broken = [job | change if i == index else job for i, job in enumerate(jobs)]
                with self.subTest(category=category, change=change), self.assertRaises(ValueError):
                    evidence.verify_jobs([{"jobs": broken}], "1", category, prefix)
            with self.assertRaises(ValueError):
                evidence.verify_jobs([{"jobs": jobs}], "1", category)
        path = self.root / "jobs.json"
        path.write_text(json.dumps([{"jobs": jobs}]), encoding="utf-8")
        command = [sys.executable, str(ROOT / "scripts/release-evidence.py"), "verify-category", "load", "1", str(path)]
        subprocess.run([*command, prefix], check=True)
        self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
