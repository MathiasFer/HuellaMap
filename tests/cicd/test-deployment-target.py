"""Offline tests for the deployment target and the plan and runtime checks of the clean stack."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import deployment_target  # noqa: E402

CLEAN = {"account_id": "111111111111", "stack": "clean-platform", "public_host": "qa.example.org"}
OLD, NEW = "sha256:" + "a" * 64, "sha256:" + "b" * 64


def load(name):
    """Import a script as if targets.json already pointed QA to the clean stack."""
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    with patch.object(deployment_target, "load", lambda environment: CLEAN):
        spec.loader.exec_module(module)
    return module


plan_check, runtime = load("check-qa-ecs-release-plan"), load("verify-qa-runtime")


class DeploymentTargetTest(unittest.TestCase):
    def targets(self, **changes):
        targets = json.loads(deployment_target.TARGETS.read_text(encoding="utf-8"))
        targets["qa"].update(changes)
        path = Path(tempfile.mkdtemp()) / "targets.json"
        path.write_text(json.dumps(targets), encoding="utf-8")
        return path

    def test_each_stack_uses_its_own_files_and_variable(self):
        values = deployment_target.workflow_environment("qa", self.targets(**CLEAN))
        self.assertEqual(values["EXPECTED_ACCOUNT_ID"], "111111111111")
        self.assertTrue((ROOT / values["TF_STACK_DIR"]).is_dir())
        self.assertEqual(values["TF_IMAGES_VARIABLE"], "release_images")
        current = deployment_target.workflow_environment("qa")
        self.assertTrue((ROOT / current["TF_STACK_DIR"] / current["TF_VARIABLES_FILE"]).is_file())

    def test_rejects_invalid_targets(self):
        prod = deployment_target.load("prod")["account_id"]
        for change in ({"account_id": prod}, {"account_id": "1"}, {"stack": "other"}, {"public_host": "a b\nX=1"}, {"x": 1}):
            with self.subTest(change), self.assertRaises(ValueError):
                deployment_target.load("qa", self.targets(**change))

    def test_workflows_do_not_pin_accounts(self):
        for workflow in (ROOT / ".github/workflows").glob("*.yml"):
            text = workflow.read_text(encoding="utf-8")
            for environment in ("qa", "prod"):
                self.assertNotIn(deployment_target.load(environment)["account_id"], text, workflow.name)


class CleanStackTest(unittest.TestCase):
    def setUp(self):
        services = [{"name": name, "repository": f"huellamap/{name}", "digest": OLD} for name in plan_check.BINDINGS]
        projections = [{"name": "search-service", "repository": "huellamap/search-service", "digest": NEW}]
        self.manifest = {"environment": "qa", "services": services, "projections": projections}
        rows = {}
        for name, (task, service, container) in plan_check.BINDINGS.items():
            same = {"container_definitions": json.dumps([{"name": container, "image": plan_check.images(self.manifest)[name]}])}
            rows[task] = {"actions": ["no-op"], "before": same, "after": same}
            rows[service] = {"actions": ["no-op"], "before": {}, "after": {}}
        image = f"{plan_check.REGISTRY}/huellamap/search-service@"
        container = {"name": "search", "environment": [{"name": "SEARCH_CONSUMER_ENABLED", "value": "true"}]}
        module = 'module.projection_ecs["search"].'
        self.task, self.service = module + "aws_ecs_task_definition.this", module + "aws_ecs_service.this"
        rows[self.task] = {"actions": ["create", "delete"], "after_unknown": {"arn": True},
                           "before": {"arn": "old", "container_definitions": json.dumps([{**container, "image": image + OLD}])},
                           "after": {"container_definitions": json.dumps([{**container, "image": image + NEW}])}}
        rows[self.service] = {"actions": ["update"], "before": {"task_definition": "old"}, "after": {},
                              "after_unknown": {"task_definition": True}}
        self.rows = rows

    def validate(self, rows):
        return plan_check.validate({"complete": True, "resource_changes": [
            {"address": address, "mode": "managed", "change": change} for address, change in rows.items()]}, self.manifest)

    def test_accepts_only_the_tested_projection_image(self):
        self.assertTrue(plan_check.REGISTRY.startswith("111111111111."))
        self.assertEqual(self.validate(self.rows), [self.service, self.task])
        for before, after in ((NEW, OLD), ('"true"', '"false"')):
            rows = deepcopy(self.rows)
            rows[self.task]["after"]["container_definitions"] = rows[self.task]["after"]["container_definitions"].replace(before, after)
            with self.subTest(after), self.assertRaises(ValueError):
                self.validate(rows)
        self.manifest["projections"] = []
        with self.assertRaises(ValueError):
            self.validate(self.rows)

    def test_rejects_the_exceptions_of_the_previous_stack(self):
        rows = deepcopy(self.rows)
        rule = plan_check.REPORTS_ROUTE_RULES[0]
        paths = lambda *values: {"condition": [{"path_pattern": [{"values": list(values)}]}]}
        rows[rule] = {"actions": ["update"], "before": paths("/api/reports"),
                      "after": paths("/api/reports", plan_check.GEOCODING_PATH)}
        with self.assertRaises(ValueError):
            self.validate(rows)

    def test_runtime_names(self):
        self.assertEqual((runtime.REPORTS_API, runtime.TARGET["public_host"]), ("huellamap-qa-reports", "qa.example.org"))


if __name__ == "__main__":
    unittest.main()
