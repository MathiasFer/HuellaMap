"""Offline regression tests for selection, Terraform and immutable QA evidence."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


affected = load("affected-components")
evidence = load("release-evidence")
runtime = load("verify-qa-runtime")
terraform = load("check-terraform-plan")


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        self.head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        self.now = datetime.now(timezone.utc)
        self.candidate = {"environment": "qa", "source_commit": self.head, "validated": False,
                          "release_id": "qa-test", "runtime_sha256": "f" * 64, "services": [{"name": "reports-service", "digest": "sha256:" + "a" * 64}]}
        self.results = dict.fromkeys(evidence.JOBS, "success")

    def test_selection_keeps_unrelated_components_untouched(self):
        cases = {
            "services/search-service/pom.xml": {"search-service"},
            "frontend/package.json": {"frontend"},
            "infrastructure/terraform/main.tf": {"terraform"},
            "docs/hm-37.md": set(),
            "contracts/events/reports/v2/schema.json": affected.PROJECTIONS | {"contracts"},
            "automation/n8n/compose.yaml": {"n8n", "reports-service"},
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(affected.affected([path]), expected)

    def test_builds_only_changed_runtime_artifacts(self):
        self.assertEqual(affected.deliverable(["services/identity-service/realm/huellamap-realm.json"]),
                         {"identity-service"})
        self.assertEqual(affected.deliverable(["services/search-service/src/test/Foo.java",
                                               "contracts/events/reports/v2/schema.json"]), set())

    def test_missing_failed_and_skipped_evidence(self):
        for value in ("skipped", "failure", None):
            results = dict(self.results)
            if value is None:
                del results["e2e"]
            else:
                results["e2e"] = value
            with self.assertRaises(ValueError):
                evidence.seal(deepcopy(self.candidate), self.head, "10", results, self.now)

    def test_exact_candidate_staleness_environment_and_digest(self):
        evidence.seal(self.candidate, self.head, "10", self.results, self.now)
        attested = deepcopy(self.candidate)
        evidence.verify(self.candidate, attested, self.head, "10", self.now)
        for commit, run, now in ((self.head, "11", self.now), ("b" * 40, "10", self.now),
                                  (self.head, "10", self.now + timedelta(days=31))):
            with self.assertRaises(ValueError):
                evidence.verify(self.candidate, attested, commit, run, now)
        tampered = deepcopy(attested)
        tampered["services"][0]["digest"] = "sha256:" + "0" * 64
        with self.assertRaises(ValueError):
            evidence.verify(tampered, attested, self.head, "10", self.now)
        with self.assertRaises(ValueError):
            evidence.verify(tampered, tampered, self.head, "10", self.now)
        wrong_env = deepcopy(attested)
        wrong_env["environment"] = "prod"
        with self.assertRaises(ValueError):
            evidence.verify(wrong_env, wrong_env, self.head, "10", self.now)

    def test_runtime_rejects_stale_and_partial_tasks(self):
        service = {"desiredCount": 1, "runningCount": 1, "pendingCount": 0, "deployments": [{}],
                   "taskDefinition": "revision"}
        task = {"lastStatus": "RUNNING", "taskDefinitionArn": "revision",
                "containers": [{"name": "reports", "imageDigest": "expected"}]}
        runtime.require_replicas(service, [task], "reports", "expected")
        for tasks, digest in (([], "expected"), ([task], "wrong")):
            with self.assertRaises(ValueError):
                runtime.require_replicas(service, tasks, "reports", digest)

    def test_plan_refuses_unapproved_and_destructive_actions(self):
        row = {"address": "example", "mode": "managed", "change": {"actions": ["update"]}}
        self.assertTrue(terraform.unauthorized({"resource_changes": [row]}, {}))
        self.assertFalse(terraform.unauthorized({"resource_changes": [row]}, {"example": ["update"]}))
        row["change"]["actions"] = ["delete", "create"]
        self.assertTrue(terraform.unauthorized({"resource_changes": [row]}, {"example": ["delete", "create"]}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
