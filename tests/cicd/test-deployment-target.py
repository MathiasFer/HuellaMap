"""Offline tests for the deployment target and the plan and runtime checks of the clean stack."""
from copy import deepcopy
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import call, patch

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
delivery, evidence = load("clean-qa-delivery"), load("release-evidence")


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
        current = deployment_target.workflow_environment("qa", self.targets(stack="platform"))
        self.assertTrue((ROOT / current["TF_STACK_DIR"] / current["TF_VARIABLES_FILE"]).is_file())

    def test_reviewed_qa_target_matches_clean_bootstrap(self):
        target = deployment_target.workflow_environment("qa")
        self.assertEqual(target["EXPECTED_ACCOUNT_ID"], "190932707962")
        self.assertEqual(target["DEPLOYMENT_STACK"], "clean-platform")
        self.assertEqual(target["PUBLIC_URL"], "https://qa.huellamap.dynv6.net")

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


class CandidateImageImportTest(unittest.TestCase):
    def test_tags_the_reference_reported_by_docker_load(self):
        archive = Path("identity-service.tar")
        loaded = "huellamap-candidate/identity-service:" + "1" * 40
        destination = "registry.example/huellamap/identity-service:release-test"
        with patch.object(delivery.clean_account, "execute",
                          return_value=SimpleNamespace(stdout=f"Loaded image: {loaded}\n".encode())) as run:
            delivery.tag_candidate_image(archive, "identity-service", destination)
        self.assertEqual(run.call_args_list, [call(["docker", "load", "-i", str(archive)]),
                                              call(["docker", "tag", loaded, destination])])

    def test_rejects_an_unnamed_or_unrelated_loaded_image(self):
        for output in (f"Loaded image ID: {OLD}", "Loaded image: unrelated:latest"):
            with self.subTest(output=output), patch.object(delivery.clean_account, "execute",
                    return_value=SimpleNamespace(stdout=(output + "\n").encode())) as run:
                with self.assertRaisesRegex(ValueError, "did not load one named candidate image"):
                    delivery.tag_candidate_image(Path("identity-service.tar"), "identity-service", "unused")
                run.assert_called_once()


class CleanStackTest(unittest.TestCase):
    def setUp(self):
        services = [{"name": name, "repository": f"huellamap/{name}", "digest": OLD} for name in plan_check.BINDINGS]
        projections = [{"name": "search-service", "repository": "huellamap/search-service", "digest": NEW}]
        self.manifest = {"environment": "qa", "services": services, "projections": projections,
                         "deployment_target": CLEAN,
                         "web": {"name": "web", "repository": "huellamap/web", "digest": OLD}}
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
        web = {"container_definitions": json.dumps([{"name": "web",
                                                       "image": f"{plan_check.REGISTRY}/huellamap/web@{OLD}"}])}
        rows['aws_ecs_task_definition.web["live"]'] = {"actions": ["no-op"], "before": web, "after": deepcopy(web)}
        rows['aws_ecs_service.web["live"]'] = {"actions": ["no-op"], "before": {}, "after": {}}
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

    def test_realm_revision_accepts_only_the_approved_identity_image_change(self):
        rows = deepcopy(self.rows)
        address = 'aws_ecs_task_definition.realm["live"]'
        image = plan_check.images(self.manifest)["identity-service"]
        containers = [{"name": "administrator", "image": image.rsplit("@", 1)[0] + "@" + NEW,
                       "command": ["bootstrap-admin"]}, {"name": "reconcile", "image": "pinned"}]
        updated = deepcopy(containers)
        updated[0]["image"] = image
        rows[address] = {"actions": ["delete", "create"],
                         "before": {"container_definitions": json.dumps(containers)},
                         "after": {"container_definitions": json.dumps(updated)}}
        self.assertIn(address, self.validate(rows))
        for field, value in (("image", containers[0]["image"]), ("command", ["start"]), ("secrets", [{"name": "OTHER"}])):
            tampered = deepcopy(updated)
            tampered[0][field] = value
            rows[address]["after"]["container_definitions"] = json.dumps(tampered)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "realm task configuration"):
                self.validate(rows)


    def test_identity_cleanup_requires_only_the_deposed_revision_one(self):
        address, _, _ = plan_check.BINDINGS["identity-service"]
        family = "huellamap-qa-identity"
        arn = f"arn:aws:ecs:us-east-1:{plan_check.ACCOUNT}:task-definition/{family}:1"
        image = plan_check.images(self.manifest)["identity-service"]
        live = {"address": address, "mode": "managed", "change": {"actions": ["no-op"], "after": {
            "family": family, "revision": 2,
            "container_definitions": json.dumps([{"name": "identity", "image": image}]),
        }}}
        old = {"address": address, "mode": "managed", "deposed": "previous", "change": {
            "actions": ["delete"], "before": {"family": family, "revision": 1, "arn": arn}, "after": None,
        }}
        plan = {"applyable": True, "resource_changes": [live, old]}
        self.assertEqual(plan_check.validate_identity_cleanup(plan, self.manifest),
                         [f"{address} (deposed revision 1)"])
        with self.assertRaisesRegex(ValueError, "only the deposed"):
            plan_check.validate_identity_cleanup({**plan, "resource_changes": [live, old, old]}, self.manifest)
        old["change"]["before"]["revision"] = 2
        with self.assertRaisesRegex(ValueError, "obsolete revision 1"):
            plan_check.validate_identity_cleanup(plan, self.manifest)

    def test_explicit_realm_recovery_allows_only_one_create(self):
        address = 'aws_ecs_task_definition.realm["live"]'
        image = plan_check.images(self.manifest)["identity-service"]
        row = {"mode": "managed", "address": address, "change": {
            "actions": ["create"], "before": None, "after": {
                "family": "huellamap-qa-identity-realm",
                "container_definitions": json.dumps([
                    {"name": "administrator", "image": image}, {"name": "reconcile"}, {"name": "rds-ca"}]),
            },
        }}
        plan = {"applyable": True, "complete": False, "resource_changes": [row]}
        self.assertEqual(plan_check.validate_realm_recovery(plan, self.manifest), [address])
        extra = {**row, "address": 'aws_ecs_service.qa_identity["live"]'}
        with self.assertRaisesRegex(ValueError, "only the missing realm task"):
            plan_check.validate_realm_recovery({**plan, "resource_changes": [row, extra]}, self.manifest)
        row["change"]["actions"] = ["delete", "create"]
        with self.assertRaisesRegex(ValueError, "only registers"):
            plan_check.validate_realm_recovery(plan, self.manifest)

    def test_rejects_the_exceptions_of_the_previous_stack(self):
        rows = deepcopy(self.rows)
        rule = plan_check.REPORTS_ROUTE_RULES[0]
        paths = lambda *values: {"condition": [{"path_pattern": [{"values": list(values)}]}]}
        rows[rule] = {"actions": ["update"], "before": paths("/api/reports"),
                      "after": paths("/api/reports", plan_check.GEOCODING_PATH)}
        with self.assertRaises(ValueError):
            self.validate(rows)

    def test_clean_web_digest_is_checked_even_on_noop(self):
        rows = deepcopy(self.rows)
        change = rows['aws_ecs_task_definition.web["live"]']
        change["after"]["container_definitions"] = change["after"]["container_definitions"].replace(OLD, NEW)
        with self.assertRaisesRegex(ValueError, "approved web"):
            self.validate(rows)

    def test_clean_projection_requires_each_serving_rule_and_gateway_route(self):
        name = "huellamap-qa-analytics"
        paths = runtime.PROJECTION_PATHS[name]
        group, listener = "group", "listener"
        rules = [{"Conditions": [
            {"Field": "path-pattern", "PathPatternConfig": {"Values": [path]}},
            {"Field": "http-request-method", "HttpRequestMethodConfig": {"Values": ["GET", "OPTIONS"]}},
        ], "Actions": [{"TargetGroupArn": group}]} for path in paths]
        routes = [{"RouteKey": f"{method} {path}", "Target": "integrations/1"}
                  for path in paths for method in ("GET", "OPTIONS")]
        response = {
            "describe-target-groups": {"TargetGroups": [{"TargetType": "ip", "LoadBalancerArns": ["origin"]}]},
            "describe-listeners": {"Listeners": [{"Protocol": "HTTPS", "ListenerArn": listener}]},
            "describe-rules": {"Rules": rules},
            "get-apis": {"Items": [{"Name": runtime.REPORTS_API, "ApiId": "api"}]},
            "get-integrations": {"Items": [{"IntegrationUri": listener, "ConnectionType": "VPC_LINK", "IntegrationId": "1"}]},
            "get-routes": {"Items": routes},
        }
        with patch.object(runtime, "aws", side_effect=lambda _, operation, *args: response[operation]):
            self.assertEqual(runtime.require_serving_rule(group, name), listener)
            routes.pop()
            with self.assertRaisesRegex(ValueError, "Projection routes"):
                runtime.require_serving_rule(group, name)

    def nine(self, changed=(), new=NEW, old=OLD):
        """The manifest and the plan of a release with the nine services, where only some images change."""
        manifest, rows = deepcopy(self.manifest), {}
        manifest["projections"] = [{"name": f"{name}-service", "repository": f"huellamap/{name}-service", "digest": new if name in changed else old}
                                   for name in ("search", "analytics", "map", *plan_check.NEW_SERVICES)]
        for name in ("identity-service", "reports-service", "web"):
            for address in ((plan_check.BINDINGS[name][:2]) if name != "web" else
                            ('aws_ecs_task_definition.web["live"]', 'aws_ecs_service.web["live"]')):
                rows[address] = deepcopy(self.rows[address])
        containers = {"enrichment": ("worker", "api"), "deduplication": ("migrate", "posts", "reports", "api"), "scraper": ("migrate", "collect")}
        for name in ("search", "analytics", "map", *plan_check.NEW_SERVICES):
            fresh = name in plan_check.NEW_SERVICES
            module = f"module.{name}[0]." if fresh else f'module.projection_ecs["{name}"].'

            def definition(digest):
                own = [{"name": item, "image": f"{plan_check.REGISTRY}/huellamap/{name}-service@{digest}", "secrets": [{"name": "A", "valueFrom": "b"}]}
                       for item in containers.get(name, (name,))]
                return {"container_definitions": json.dumps([*([{"name": "storage-credentials", "image": "renewer@" + OLD}] if fresh else []), *own])}

            moved = name in changed
            rows[module + "aws_ecs_task_definition.this"] = {
                "actions": ["create", "delete"] if moved else ["no-op"], "before": definition(old), "after": definition(new if moved else old)}
            if name != "scraper":
                rows[module + ("aws_ecs_service.this" + ('["live"]' if fresh else ""))] = {
                    "actions": ["update"] if moved else ["no-op"], "before": {"task_definition": "x"}, "after": {},
                    "after_unknown": {"task_definition": moved}}

        def schedule(revision):
            return {"state": "DISABLED", "target": [{"arn": "cluster", "ecs_parameters": [{"launch_type": "FARGATE", **revision}]}]}

        rows[plan_check.SCRAPER_SCHEDULE] = {"actions": ["update"], "before": schedule({"task_definition_arn": "old"}), "after": schedule({}), "after_unknown": {
            "target": [{"ecs_parameters": [{"task_definition_arn": True}]}]}} if "scraper" in changed else {
            "actions": ["no-op"], "before": {}, "after": {}}
        self.manifest = manifest
        return rows

    def test_a_release_and_its_rollback_move_only_the_changed_new_service(self):
        for name in ("map", *plan_check.NEW_SERVICES):
            module = f"module.{name}[0]." if name in plan_check.NEW_SERVICES else f'module.projection_ecs["{name}"].'
            expected = {module + "aws_ecs_task_definition.this"} | (
                {plan_check.SCRAPER_SCHEDULE} if name == "scraper" else
                {module + "aws_ecs_service.this" + ('["live"]' if name in plan_check.NEW_SERVICES else "")})
            for new, old in ((NEW, OLD), (OLD, NEW)):  # The second one goes back to the previous manifest.
                with self.subTest(name=name, new=new):
                    self.assertEqual(set(self.validate(self.nine((name,), new, old))), expected)
        self.assertEqual(self.validate(self.nine()), [])

    def test_a_new_service_can_only_change_its_image(self):
        task = "module.deduplication[0].aws_ecs_task_definition.this"
        for before, after, count in ((NEW, OLD, 1), ('"valueFrom": "b"', '"valueFrom": "c"', 1), ("renewer@" + OLD, "renewer@" + NEW, 1)):
            rows = self.nine(("deduplication",))
            definition = rows[task]["after"]["container_definitions"]
            self.assertIn(before, definition)
            rows[task]["after"]["container_definitions"] = definition.replace(before, after, count)
            with self.subTest(after=after), self.assertRaises(ValueError):
                self.validate(rows)
        # A service that did not change may not be touched, and one that the release has may not be missing.
        rows = self.nine(("map",))
        rows["module.organization[0].aws_ecs_service.this[\"live\"]"]["actions"] = ["update"]
        with self.assertRaisesRegex(ValueError, "Unexpected planned resource"):
            self.validate(rows)
        rows = self.nine()
        del rows["module.scraper[0].aws_ecs_task_definition.this"]
        with self.assertRaisesRegex(ValueError, "Missing clean resources for scraper"):
            self.validate(rows)

    def test_the_scraper_schedule_only_follows_its_revision(self):
        for change in (lambda row: row["after"].update(state="ENABLED"),
                       lambda row: row["after"]["target"][0].update(arn="other"),
                       lambda row: row["after_unknown"]["target"][0].update(role_arn=True),
                       lambda row: row.update(actions=["delete", "create"])):
            rows = self.nine(("scraper",))
            change(rows[plan_check.SCRAPER_SCHEDULE])
            with self.assertRaises(ValueError):
                self.validate(rows)

    def test_a_rollback_to_a_release_without_the_new_services_is_refused(self):
        rows = self.nine(("map",))
        self.manifest["projections"] = self.manifest["projections"][:2]
        with self.assertRaisesRegex(ValueError, "Unexpected planned resource"):
            self.validate(rows)

    def test_runtime_scope_has_none_or_all_of_the_new_services(self):
        self.nine()
        self.assertEqual(len(runtime.clean_services(self.manifest)), 10)
        self.manifest["projections"].pop()
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            runtime.clean_services(self.manifest)
        self.manifest["projections"] = self.manifest["projections"][:2]
        self.assertEqual(len(runtime.clean_services(self.manifest)), 5)

    def test_every_container_of_a_new_service_runs_the_approved_image(self):
        renewer = {"name": runtime.RENEWER, "image": "other"}
        good = [renewer, {"name": "migrate", "image": "approved"}, {"name": "collect", "image": "approved"}]
        runtime.require_images(good, "approved", {"migrate", "collect"})
        for bad in (good[:2], [*good[:2], {"name": "collect", "image": "old"}], [*good, {"name": "extra", "image": "other"}]):
            with self.assertRaises(ValueError):
                runtime.require_images(bad, "approved", {"migrate", "collect"})
        entry = {"name": "scraper-service", "repository": "huellamap/scraper-service", "digest": NEW}
        image = f"{CLEAN['account_id']}.dkr.ecr.us-east-1.amazonaws.com/huellamap/scraper-service@{NEW}"
        definition = {"taskDefinition": {"taskDefinitionArn": "arn", "containerDefinitions": [
            {**item, "image": image if item is not renewer else "other"} for item in good]}}
        with patch.object(runtime, "aws", return_value=definition):
            self.assertEqual(runtime.verify_scraper(entry, dict(runtime.SCRAPER))["revision"], "arn")
            for changes in ({"digest": OLD}, None):
                with self.assertRaises(ValueError):
                    runtime.verify_scraper({**entry, **(changes or {})}, {**runtime.SCRAPER, **({} if changes else {"service": "other"})})

    def test_new_service_requires_its_rule_and_its_gateway_routes(self):
        name, group, listener = "huellamap-qa-organization", "group", "listener"
        paths, methods, prefix = runtime.NEW_RULES[name]
        rules = [{"Conditions": [{"Field": "path-pattern", "PathPatternConfig": {"Values": sorted(paths)}},
                                 {"Field": "http-request-method", "HttpRequestMethodConfig": {"Values": sorted(one)}}],
                  "Actions": [{"TargetGroupArn": group}]} for one in methods]
        self.assertEqual(len(rules), 2)
        routes = [{"RouteKey": f"GET {prefix}/mine", "Target": "integrations/1"}, {"RouteKey": "GET /api/reports", "Target": "integrations/2"}]
        response = {
            "describe-target-groups": {"TargetGroups": [{"TargetType": "ip", "LoadBalancerArns": ["origin"]}]},
            "describe-listeners": {"Listeners": [{"Protocol": "HTTPS", "ListenerArn": listener}]},
            "describe-rules": {"Rules": rules}, "get-apis": {"Items": [{"Name": runtime.REPORTS_API, "ApiId": "api"}]},
            "get-integrations": {"Items": [{"IntegrationUri": listener, "ConnectionType": "VPC_LINK", "IntegrationId": "1"}]},
            "get-routes": {"Items": routes},
        }
        with patch.object(runtime, "aws", side_effect=lambda _, operation, *args: response[operation]):
            self.assertEqual(runtime.require_serving_rule(group, name), listener)
            routes[0]["Target"] = "integrations/2"
            with self.assertRaisesRegex(ValueError, "Routes of a new service"):
                runtime.require_serving_rule(group, name)
            changed = json.loads(json.dumps(rules))
            changed[1]["Actions"][0]["TargetGroupArn"] = "unrelated"
            other = json.loads(json.dumps(rules))
            other[1]["Conditions"][1]["HttpRequestMethodConfig"]["Values"] = ["PATCH"]
            for wrong in (changed, other, rules[:1], [*rules, rules[1]], []):
                response["describe-rules"] = {"Rules": wrong}
                with self.assertRaisesRegex(ValueError, "canonical serving route"):
                    runtime.require_serving_rule(group, name)

    def test_the_verifier_knows_the_rules_of_terraform(self):
        text = (ROOT / "infrastructure/terraform/stacks/clean-platform/integration.tf").read_text(encoding="utf-8")
        for paths, methods, _ in runtime.NEW_RULES.values():
            quoted = lambda values: "[" + ", ".join(f'"{value}"' for value in values) + "]"
            for one in methods:
                order = [method for method in ("GET", "POST", "PUT", "DELETE") if method in one]
                self.assertIn(f"paths = {quoted(sorted(paths))}, methods = {quoted(order)}", text)
                self.assertLessEqual(len(paths) + len(one), 5, "AWS refuses the rule")

    def test_runtime_names(self):
        self.assertEqual((runtime.REPORTS_API, runtime.TARGET["public_host"]), ("huellamap-qa-reports", "qa.example.org"))


def wrap(values):
    return json.dumps({delivery.clean_account.SEPARATED: values})


class CleanDeliveryTest(unittest.TestCase):
    def inputs(self):
        return {"environment": "qa", "aws_region": "us-east-1", "project_name": "huellamap",
                "expected_account_id": CLEAN["account_id"], "identity_ecs": {"hostname": CLEAN["public_host"]},
                "persistent": {"vpc_id": "vpc-1"}}

    def test_backend_and_configuration_are_bound_to_the_manifest(self):
        values = self.inputs()
        with tempfile.TemporaryDirectory() as work, patch.object(deployment_target, "load", return_value=CLEAN):
            work = Path(work)
            manifest = {"deployment_target": CLEAN, "terraform_inputs_sha256": delivery.inputs_hash(values)}
            (work / "release.json").write_text(json.dumps(manifest), encoding="utf-8")
            with patch.dict(os.environ, {"QA_CLEAN_TFVARS_JSON": wrap(values)}):
                delivery.prepare(work)
            self.assertIn('allowed_account_ids = ["111111111111"]', (work / "clean.backend.hcl").read_text())
            self.assertIn('"clean-disposable/qa.tfstate"', (work / "clean.backend.hcl").read_text())
            self.assertEqual(json.loads((work / "clean.tfvars.json").read_text()), values)
            values["events"] = {"outbox": True}
            with patch.dict(os.environ, {"QA_CLEAN_TFVARS_JSON": wrap(values)}), self.assertRaisesRegex(
                    ValueError, "different deployment target or Terraform configuration"):
                delivery.prepare(work)
        with self.assertRaisesRegex(ValueError, "persistent resources"):
            delivery.tf_inputs(CLEAN, wrap({**self.inputs(), "persistent": None}))
        with self.assertRaisesRegex(ValueError, "exclusively"):
            delivery.tf_inputs(CLEAN, wrap({**self.inputs(), "release_images": {"web": OLD}}))

    def test_the_old_and_the_new_workflows_refuse_the_input_of_each_other(self):
        with self.assertRaisesRegex(ValueError, "before the separation"):
            delivery.tf_inputs(CLEAN, json.dumps(self.inputs()))
        # The first check of the workflows without the separation.
        new = json.loads(wrap(self.inputs()))
        self.assertIsNone(new.get("expected_account_id"))
        self.assertEqual(delivery.tf_inputs(CLEAN, json.dumps(new)), self.inputs())

    def test_a_release_sealed_before_the_separation_needs_new_evidence(self):
        """Rollback refuses its old input, also if the manifest is edited to look like a new one."""
        current, old = self.inputs(), {**self.inputs(), "persistent": None}
        with tempfile.TemporaryDirectory() as work, patch.object(deployment_target, "load", return_value=CLEAN):
            path = Path(work) / "release.json"
            path.write_text(json.dumps({"deployment_target": CLEAN, "terraform_inputs_sha256": delivery.inputs_hash(old)}), encoding="utf-8")
            for values, message in ((current, "different deployment target or Terraform configuration"), (old, "persistent resources")):
                with patch.dict(os.environ, {"QA_CLEAN_TFVARS_JSON": wrap(values)}), self.assertRaisesRegex(ValueError, message):
                    delivery.prepare(work)
            self.assertEqual([item.name for item in Path(work).iterdir()], ["release.json"])

    def test_clean_candidate_binds_every_image_and_the_web(self):
        candidate = {"images": {name: OLD for name in delivery.clean_account.SERVICES}, "frontend_sha256": "d" * 64}
        entries = [{"name": name, "image_config_digest": OLD} for name in delivery.clean_account.SERVICES]
        manifest = {"deployment_target": CLEAN, "terraform_inputs_sha256": "e" * 64,
                    "services": entries[:2], "projections": entries[2:],
                    "web": {"name": "web", "repository": "huellamap/web", "bundle_sha256": "d" * 64,
                            "digest": NEW, "image_config_digest": OLD}}
        with patch.object(evidence.subprocess, "check_output", return_value=json.dumps({"qa": CLEAN}).encode()):
            evidence.check_bundle(manifest, "revision", candidate)
            for where, field, value in [
                (manifest["web"], "bundle_sha256", "f" * 64),
                (manifest["projections"][0], "image_config_digest", NEW),
                (manifest, "terraform_inputs_sha256", ""),
            ]:
                old = where[field]
                where[field] = value
                try:
                    with self.assertRaises(ValueError):
                        evidence.check_bundle(manifest, "revision", candidate)
                finally:
                    where[field] = old


    def test_a_release_of_nine_services_is_sealed_and_fits_in_its_parameter(self):
        names = (*delivery.clean_account.SERVICES, *sorted(evidence.EXTENDED))
        self.assertEqual(evidence.EXTENDED, {f"{name}-service" for name in delivery.clean_account.INTEGRATION})
        entries = [{"name": name, "repository": f"huellamap/{name}", "tag": "release-" + "a" * 24, "digest": NEW, "image_config_digest": OLD}
                   for name in names]
        commit = "1" * 40
        manifest = {"schema": 1, "environment": "qa", "source_ref": "refs/heads/qa", "source_commit": commit,
                    "release_id": f"qa-{commit[:12]}-49211302461-1", "validated": False, "validated_at": None, "created_at": "2026-12-30T00:00:00Z",
                    "deployment_target": CLEAN, "terraform_inputs_sha256": "e" * 64, "runtime_sha256": "f" * 64,
                    "services": entries[:2], "projections": entries[2:],
                    "web": {"name": "web", "repository": "huellamap/web", "tag": "release-" + "a" * 24, "bundle_sha256": "d" * 64,
                            "digest": NEW, "image_config_digest": OLD}}
        candidate = {"run_id": "49211302461", "attempt": "1", "tree": "2" * 40, "head_sha": "3" * 40, "sha256": "4" * 64,
                     "frontend_sha256": "d" * 64, "images": dict.fromkeys(names, OLD)}
        now, passed = datetime.now(timezone.utc), dict.fromkeys(evidence.JOBS, "success")
        with patch.object(evidence, "check_bundle"), patch.object(evidence, "config_hash", return_value="5" * 64), patch.object(
                evidence, "tree_of", return_value="2" * 40):
            partial = {**deepcopy(manifest), "projections": entries[2:-1]}
            with self.assertRaisesRegex(ValueError, "none or all"):
                evidence.seal(partial, commit, "49211302461", passed, now, candidate=candidate)
            evidence.seal(manifest, commit, "49211302461", passed, now, candidate=candidate)
            evidence.verify(manifest, deepcopy(manifest), commit, "49211302461", now)
        self.assertIn("candidate-external-publication", manifest["coverage"]["e2e"])
        self.assertIn("external-posts", manifest["coverage"]["unverified_live"])
        size = len(json.dumps(manifest, separators=(",", ":")))
        self.assertTrue(4096 < size < 8192, f"{size} bytes: SSM takes 4 KB in a standard parameter and 8 KB in an advanced one")
        workflow = (ROOT / ".github/workflows/deploy-qa.yml").read_text(encoding="utf-8")
        self.assertIn('--name "$base/$release_id" --type String --tier Intelligent-Tiering', workflow)

    def test_production_requires_complete_clean_qa_evidence_and_preserves_digests(self):
        prod = {"account_id": "222222222222", "stack": "clean-platform", "public_host": "prod.example.org"}
        values = self.inputs() | {"environment": "prod", "expected_account_id": prod["account_id"],
                                  "identity_ecs": {"hostname": prod["public_host"]}}
        names = delivery.clean_account.SERVICES + ("web",)
        entries = [{"name": name, "repository": f"huellamap/{name}", "digest": OLD} for name in names]
        qa = {"environment": "qa", "deployment_target": CLEAN, "validated": True,
              "quality_gates": dict.fromkeys(("unit", "functional", "load", "e2e"), "passed"),
              "services": entries[:2], "projections": entries[2:4], "web": entries[4]}
        with tempfile.TemporaryDirectory() as folder, patch.object(
                deployment_target, "load", side_effect=lambda environment: {"qa": CLEAN, "prod": prod}[environment]
        ), patch.dict(os.environ, {"PROD_CLEAN_TFVARS_JSON": json.dumps(values)}):
            src, out = Path(folder) / "qa.json", Path(folder) / "release.json"
            src.write_text(json.dumps(qa), encoding="utf-8")
            delivery.bind_production(src, out)
            manifest = json.loads(out.read_text())
            self.assertFalse(manifest["validated"])
            self.assertEqual(manifest["deployment_target"], prod)
            self.assertEqual(manifest["services"] + manifest["projections"] + [manifest["web"]], entries)
            delivery.prepare(Path(folder), "prod")
            self.assertIn("clean-platform/prod.tfstate", (Path(folder) / "clean.backend.hcl").read_text())
            nine = [{"name": name, "repository": f"huellamap/{name}", "digest": OLD} for name in sorted(evidence.EXTENDED)]
            for partial in (qa | {"projections": []},
                            qa | {"projections": qa["projections"] + nine},  # Production does not run the new services.
                            qa | {"quality_gates": qa["quality_gates"] | {"load": "skipped"}},
                            qa | {"web": qa["web"] | {"digest": "latest"}}):
                src.write_text(json.dumps(partial), encoding="utf-8")
                with self.assertRaises(ValueError):
                    delivery.bind_production(src, out)


if __name__ == "__main__":
    unittest.main()
