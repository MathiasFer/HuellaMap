"""Offline regression tests for selection, Terraform and immutable QA evidence."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]

sys.path.insert(0, str(ROOT / "scripts"))


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


import deployment_target

affected = load("affected-components")
evidence = load("release-evidence")
runtime = load("verify-qa-runtime")
terraform = load("check-terraform-plan")
java = load("qa-java-tests")
# These fixtures model historical platform resource addresses. Clean plans have separate tests.
with patch.object(deployment_target, "load", return_value={
    "account_id": "485209667102", "stack": "platform", "public_host": "qa.huellamap.dynv6.net",
}):
    qa_release = load("check-qa-ecs-release-plan")


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        self.head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        self.now = datetime.now(timezone.utc)
        self.candidate = {"environment": "qa", "source_commit": self.head, "validated": False,
                          "release_id": "qa-test", "runtime_sha256": "f" * 64,
                          "frontend": {"sha256": "b" * 64, "key": f"releases/{self.head}/1-1/frontend.tgz"},
                          "services": [{"name": name, "digest": "sha256:" + "a" * 64}
                                       for name in sorted(evidence.BASE_SERVICES)]}
        self.results = dict.fromkeys(evidence.JOBS, "success")
        self.pre = {"run_id": "7", "attempt": "1", "head_sha": "c" * 40, "sha256": "d" * 64,
                    "tree": subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=ROOT, text=True).strip(),
                    "frontend_sha256": "b" * 64,
                    "images": {name: "sha256:" + "e" * 64 for name in sorted(evidence.BASE_SERVICES)}}

    def test_selection_keeps_unrelated_components_untouched(self):
        cases = {
            "services/search-service/pom.xml": {"search-service"},
            "frontend/package.json": {"frontend"},
            "infrastructure/terraform/main.tf": {"terraform"},
            "docs/hm-37.md": set(),
            ".gitleaksignore": set(),
            "infrastructure/database-bootstrap/backup.sh": {"identity-service", "reports-service", "search-service",
                                                            "analytics-service", "frontend", "n8n", "contracts", "tooling"},
            "apps/new-runtime/package.json": {"tooling", "unclassified"},
            "contracts/events/reports/v2/schema.json": {"reports-service", "search-service", "analytics-service",
                                                       "map-service", "deduplication-service", "contracts"},
            "contracts/events/reports/v1/schema.json": {"reports-service", "search-service", "analytics-service", "contracts"},
            "contracts/events/reports/webhook/schema.json": {"reports-service", "n8n", "contracts"},
            "contracts/events/scraper/v1/schema.json": {"scraper-service", "enrichment-service", "contracts"},
            "contracts/events/enrichment/v1/schema.json": {"enrichment-service", "deduplication-service", "contracts"},
            "contracts/events/deduplication/v1/schema.json": {"deduplication-service", "reports-service", "contracts"},
            "services/map-service/src/main/java/Example.java": {"map-service"},
            "services/organization-service/src/main/java/Example.java": {"organization-service"},
            "services/scraper-service/tests/test_events.py": {"scraper-service"},
            "automation/n8n/compose.yaml": {"n8n", "reports-service"},
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(affected.affected([path]), expected)

    def test_extended_test_paths_do_not_trigger_image_builds(self):
        self.assertEqual(affected.deliverable(["services/enrichment-service/tests/test_contract.py"]), set())
        self.assertEqual(affected.deliverable(["services/enrichment-service/src/enrichment/events.py"]),
                         {"enrichment-service"})

    def test_native_dependencies_do_not_trigger_cloud_delivery(self):
        cases = {
            "apps/android/android/app/build.gradle": {"android"},
            "apps/desktop/src/routing.cjs": {"desktop"},
            "tests/native/windows_smoke.py": {"desktop"},
            "apps/build-web.mjs": affected.NATIVE_PACKAGES,
            ".github/workflows/native-packages.yml": affected.NATIVE_PACKAGES,
            "frontend/src/apiBase.ts": affected.NATIVE_PACKAGES,
            "frontend/src/platform/platform.test.ts": set(),
            "services/reports-service/Dockerfile": set(),
            "apps/android/README.md": set(),
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(affected.native_affected([path]), expected)
                if path.startswith(("apps/", "tests/native/")) or path == affected.NATIVE_WORKFLOW:
                    self.assertFalse(affected.affected([path]))
                    self.assertFalse(affected.deliverable([path]))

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
            with self.assertRaisesRegex(ValueError, "candidate job"):
                evidence.seal(deepcopy(self.candidate), self.head, "10", results, self.now, candidate=self.pre)

    def test_exact_candidate_staleness_environment_and_digest(self):
        evidence.seal(self.candidate, self.head, "10", self.results, self.now, candidate=self.pre)
        # Same pattern as manifest_validate in scripts/lib/release.sh (Deploy QA run 49197010974 failed on it).
        self.assertRegex(self.candidate["validated_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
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

    def test_rejects_different_promotion_configuration_and_forged_hash(self):
        evidence.seal(self.candidate, self.head, "10", self.results, self.now, candidate=self.pre)
        with patch.object(evidence, "config_hash", side_effect=["f" * 64, "0" * 64]):
            updated = deepcopy(self.candidate)
            updated["configuration_sha256"] = "f" * 64
            updated["quality_gates"]["candidate_sha256"] = evidence.fingerprint(updated)
            with self.assertRaisesRegex(ValueError, "Promotion configuration"):
                evidence.verify(updated, updated, self.head, "10", self.now, "target")
        updated["configuration_sha256"] = "0" * 64
        updated["quality_gates"]["candidate_sha256"] = evidence.fingerprint(updated)
        with self.assertRaisesRegex(ValueError, "candidate evidence"):
            evidence.verify(updated, updated, self.head, "10", self.now)

    def test_pre_merge_candidate_must_match_tree_and_web_bundle(self):
        with self.assertRaisesRegex(ValueError, "pre-merge candidate"):
            evidence.seal(deepcopy(self.candidate), self.head, "10", self.results, self.now)
        other_bundle = deepcopy(self.candidate)
        other_bundle["frontend"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "web bundle"):
            evidence.seal(other_bundle, self.head, "10", self.results, self.now, candidate=self.pre)
        evidence.seal(self.candidate, self.head, "10", self.results, self.now, candidate=self.pre)
        evidence.verify(self.candidate, deepcopy(self.candidate), self.head, "10", self.now)
        with patch.object(evidence, "tree_of", return_value="0" * 40):
            with self.assertRaisesRegex(ValueError, "different tree"):
                evidence.verify(self.candidate, deepcopy(self.candidate), self.head, "10", self.now)
            # Only a valid digest-pin promotion may deploy its parent's candidate.
            with patch.object(evidence, "check_pin_promotion") as pin:
                evidence.verify(self.candidate, deepcopy(self.candidate), self.head, "10", self.now)
                self.assertEqual(pin.call_args.args[2], evidence.deployed_digests(self.candidate))

    def test_digest_pin_promotion_changes_only_approved_digests_to_staged_values(self):
        def tfvars(identity="1", reports="2", search="3", analytics="4", other="5", count="1"):
            d = lambda c: "sha256:" + c * 64
            return "\n".join([
                "reports_ecs = {", f'  image_digest = "{d(other)}"', "}",
                "identity_qa_ecs = {", f'  digest        = "{d(identity)}"', f"  desired_count = {count}", "}",
                "reports_ecs_intermediary = {", "  environment = {", '    A = "b"', "  }",
                f'  image_digest       = "{d(reports)}"', "}",
                "projection_ecs = {", "  search = {", f'    image_digest = "{d(search)}"', "  }",
                "  analytics = {", f'    image_digest = "{d(analytics)}"', "  }", "}"]) + "\n"
        staged = {"identity-service": "sha256:" + "a" * 64, "reports-service": "sha256:" + "b" * 64,
                  "search-service": "sha256:" + "c" * 64, "analytics-service": "sha256:" + "e" * 64}
        files = {"old": tfvars(), "new": tfvars("a", "b", "c", "e")}
        check = lambda digests=staged, paths=(evidence.PIN_FILE,): evidence.check_pin_promotion("old", "new", digests)
        with patch.object(evidence, "file_at", side_effect=lambda rev: files[rev]), \
                patch.object(evidence, "changed_paths", return_value=[evidence.PIN_FILE]):
            check()
            cases = {
                "other Terraform setting": tfvars("a", "b", "c", "e", count="2"),
                "unapproved digest field": tfvars("a", "b", "c", "e", other="9"),
                "pin differs from staged": tfvars("a", "b", "c", "f"),
            }
            for name, text in cases.items():
                files["new"] = text
                with self.subTest(name), self.assertRaises(ValueError):
                    check()
            files["new"] = tfvars("a", "b", "c", "4")
            check({key: value for key, value in staged.items() if key != "analytics-service"})
            files["new"] = tfvars("a", "b", "c", "e")
            with self.assertRaises(ValueError):
                check({key: value for key, value in staged.items() if key != "analytics-service"})
        with patch.object(evidence, "file_at", side_effect=lambda rev: files[rev]), \
                patch.object(evidence, "changed_paths", return_value=[evidence.PIN_FILE, "scripts/x.py"]):
            with self.assertRaises(ValueError):
                check()

    def test_actions_job_evidence_must_pass_on_the_same_attempt(self):
        jobs = [dict(name=name, status="completed", conclusion="success", run_attempt=2)
                for name in sorted(evidence.ACTIONS_JOBS)]
        evidence.verify_jobs([{"jobs": jobs}], "2")
        for invalid in (jobs[1:], jobs + jobs[:1],
                        [dict(jobs[0], conclusion="skipped"), *jobs[1:]],
                        [dict(jobs[0], run_attempt=1), *jobs[1:]]):
            with self.assertRaises(ValueError):
                evidence.verify_jobs([{"jobs": invalid}], "2")

    def test_runtime_rejects_stale_and_partial_tasks(self):
        service = {"desiredCount": 1, "runningCount": 1, "pendingCount": 0, "deployments": [{}],
                   "taskDefinition": "revision"}
        task = {"lastStatus": "RUNNING", "taskDefinitionArn": "revision",
                "containers": [{"name": "reports", "imageDigest": "expected"}]}
        runtime.require_replicas(service, [task], "reports", "expected")
        for tasks, digest in (([], "expected"), ([task], "wrong")):
            with self.assertRaises(ValueError):
                runtime.require_replicas(service, tasks, "reports", digest)

    def test_qa_java_selection_and_execution(self):
        for value in ("", "[", "null", "{}", "[]", '["unknown"]', '["reports-service","reports-service"]'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                java.select(value)
        selected = java.select('["reports-service","search-service","analytics-service"]')
        with patch.object(java.subprocess, "run") as run:
            java.run("unit", selected)
            self.assertEqual(run.call_count, 3)
            self.assertTrue(all(call.kwargs["check"] for call in run.call_args_list))
            self.assertEqual([call.kwargs["cwd"].name for call in run.call_args_list], selected)

    def test_live_candidate_scope_and_target_health_fail_closed(self):
        extra = deepcopy(self.candidate)
        extra["services"].append({"name": "search-service"})
        with self.assertRaisesRegex(ValueError, "coverage"):
            evidence.seal(extra, self.head, "10", self.results, self.now, candidate=self.pre)
        evidence.seal(self.candidate, self.head, "10", self.results, self.now, candidate=self.pre)
        self.assertIn("analytics-api-and-dashboard", self.candidate["coverage"]["unverified_live"])
        expected = {("10.0.0.2", 8080)}
        healthy = {"Target": {"Id": "10.0.0.2", "Port": 8080}, "TargetHealth": {"State": "healthy"}}
        runtime.require_target_health([healthy], expected)
        wrong = dict(healthy, Target={"Id": "10.0.0.3", "Port": 8080})
        for invalid in ([], [wrong], [healthy, wrong], [dict(healthy, TargetHealth={"State": "initial"})]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                runtime.require_target_health(invalid, expected)

    def test_public_route_must_reach_candidate_target(self):
        response = [
            {"TargetGroups": [{"TargetType": "ip", "LoadBalancerArns": ["alb"]}]},
            {"Listeners": [{"Protocol": "HTTPS", "ListenerArn": "listener"}]},
            {"Rules": [{"Conditions": [{"Field": "path-pattern", "Values": ["/auth", "/auth/*"]},
                                      {"Field": "host-header", "Values": ["qa.huellamap.dynv6.net"]}],
                        "Actions": [{"TargetGroupArn": "candidate"}]}]},
        ]
        with patch.object(runtime, "aws", side_effect=response):
            self.assertEqual(runtime.require_serving_rule("candidate", "huellamap-qa-identity-ecs"), "listener")
        response[2]["Rules"][0]["Actions"][0]["TargetGroupArn"] = "unrelated"
        with patch.object(runtime, "aws", side_effect=response), self.assertRaises(ValueError):
            runtime.require_serving_rule("candidate", "huellamap-qa-identity-ecs")

        # Reports' public rule also forwards geocoding (Deploy QA run 49204848718); exactly those paths.
        def reports(paths):
            return [
                {"TargetGroups": [{"TargetType": "ip", "LoadBalancerArns": ["alb"]}]},
                {"Listeners": [{"Protocol": "HTTPS", "ListenerArn": "listener"}]},
                {"Rules": [{"Conditions": [{"Field": "path-pattern", "Values": paths},
                                          {"Field": "host-header", "Values": ["qa.huellamap.dynv6.net"]}],
                            "Actions": [{"TargetGroupArn": "candidate"}]}]},
            ]
        with patch.object(runtime, "aws", side_effect=reports(["/api/reports", "/api/reports/*", "/api/geocoding/*"])):
            self.assertEqual(runtime.require_serving_rule("candidate", "huellamap-qa-reports"), "listener")
        for paths in (["/api/reports", "/api/reports/*"], ["/api/reports", "/api/reports/*", "/api/geocoding/*", "/*"]):
            with patch.object(runtime, "aws", side_effect=reports(paths)), self.assertRaises(ValueError):
                runtime.require_serving_rule("candidate", "huellamap-qa-reports")

    def test_ecs_rollout_only_changes_selected_image_and_service_revision(self):
        manifest = {"environment": "qa", "services": [
            {"name": service, "repository": f"huellamap/{service}", "digest": "sha256:" + "a" * 64}
            for service in qa_release.BINDINGS
        ]}
        rows = []
        for service, (task, ecs, container) in qa_release.BINDINGS.items():
            image = qa_release.images(manifest)[service]
            changed = service == "reports-service"
            original = "sha256:" + "b" * 64 if changed else "sha256:" + "a" * 64
            before = [{"name": container, "image": f"{image.split('@')[0]}@{original}", "environment": []}]
            after = [{"name": container, "image": image}]
            rows += [
                {"address": task, "mode": "managed", "change": {
                    "actions": ["create", "delete"] if changed else ["no-op"],
                    "before": {"container_definitions": qa_release.json.dumps(before), "cpu": "512"},
                    "after": {"container_definitions": qa_release.json.dumps(after), "cpu": "512"}}},
                {"address": ecs, "mode": "managed", "change": {
                    "actions": ["update"] if changed else ["no-op"],
                    "before": {"task_definition": "previous", "desired_count": 1},
                    "after": {"task_definition": None if changed else "previous", "desired_count": 1},
                    "after_unknown": {"task_definition": changed}}},
            ]
        plan = {"complete": True, "errored": False, "resource_changes": rows}
        self.assertEqual(len(qa_release.validate(plan, manifest)), 2)
        for mutation in ("wrong_digest", "destructive", "service_scale", "unrelated"):
            altered = deepcopy(plan)
            records = altered["resource_changes"]
            if mutation == "wrong_digest":
                records[2]["change"]["after"]["container_definitions"] = records[2]["change"]["before"]["container_definitions"]
            elif mutation == "destructive":
                records[2]["change"]["actions"] = ["delete", "create"]
            elif mutation == "service_scale":
                records[3]["change"]["after"]["desired_count"] = 2
            else:
                records.append({"address": "unrelated", "mode": "managed", "change": {"actions": ["update"]}})
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                qa_release.validate(altered, manifest)

    def test_live_ecs_defaults_are_not_configuration_changes(self):
        # The live revision carries ECS defaults the rendered configuration omits (observed in QA).
        live = {"name": "identity", "image": "x", "cpu": 0, "systemControls": [], "volumesFrom": [],
                "portMappings": [{"containerPort": 8080, "hostPort": 8080, "protocol": "tcp"}]}
        rendered = {"name": "identity", "image": "x", "portMappings": [{"containerPort": 8080, "protocol": "tcp"}]}
        self.assertEqual(qa_release.container_settings([live]), qa_release.container_settings([rendered]))
        for change in ({"cpu": 512}, {"portMappings": [{"containerPort": 8080, "hostPort": 9090, "protocol": "tcp"}]},
                       {"portMappings": [{"containerPort": 8081, "protocol": "tcp"}]}, {"essential": False}):
            with self.subTest(change=change):
                self.assertNotEqual(qa_release.container_settings([live]),
                                    qa_release.container_settings([{**rendered, **change}]))

    def test_unset_optional_fields_are_not_changes(self):
        change = {"before": {"ipc_mode": "", "pid_mode": None, "track_latest": False, "tags": {}, "cpu": "1024"},
                  "after": {"ipc_mode": None, "pid_mode": "", "track_latest": None, "tags": None, "cpu": "1024"}}
        qa_release.check_fields(change, set(), "task")
        for key, before, after, unknown in (("ipc_mode", "", "task", False), ("pid_mode", "host", None, False),
                                            ("track_latest", False, True, False), ("cpu", "1024", "2048", False),
                                            ("ipc_mode", None, None, True)):
            altered = deepcopy(change)
            altered["before"][key], altered["after"][key] = before, after
            if unknown:
                altered["after_unknown"] = {key: True}
            with self.subTest(key=key, before=before, after=after), self.assertRaisesRegex(ValueError, key):
                qa_release.check_fields(altered, set(), "task")
        both = deepcopy(change)
        both["after"].update(ipc_mode="task", cpu="2048")
        with self.assertRaisesRegex(ValueError, "cpu, ipc_mode"):
            qa_release.check_fields(both, set(), "task")

    def test_observed_qa_release_plan_shape_is_accepted(self):
        """Mirrors the provider output of the local QA plan diagnosis (2026-12-13), values masked."""
        digest = {name: "sha256:" + char * 64 for name, char in
                  (("identity-service", "1"), ("reports-service", "2"), ("search-service", "3"), ("analytics-service", "4"))}
        manifest = {"environment": "qa",
                    "services": [{"name": n, "repository": f"huellamap/{n}", "digest": digest[n]}
                                 for n in ("identity-service", "reports-service")],
                    "projections": [{"name": n, "repository": f"huellamap/{n}", "digest": digest[n]}
                                    for n in ("search-service", "analytics-service")]}
        image = lambda name, value: f"{qa_release.REGISTRY}/huellamap/{name}@{value}"
        nested = {"docker_volume_configuration": [], "efs_volume_configuration": [],
                  "fsx_windows_file_server_volume_configuration": [], "s3files_volume_configuration": []}
        service_unknown = {"task_definition": True, "deployment_circuit_breaker": [{}],
                           "deployment_controller": [{}], "load_balancer": [{"advanced_configuration": []}],
                           "deployment_configuration": [{"canary_configuration": [], "lifecycle_hook": [],
                                                         "linear_configuration": []}],
                           "network_configuration": [{"security_groups": [False], "subnets": [False, False]}]}
        service_state = {"task_definition": "previous", "desired_count": 1,
                         "deployment_circuit_breaker": [{"enable": True, "rollback": True}],
                         "deployment_controller": [{"type": "ECS"}],
                         "network_configuration": [{"assign_public_ip": True, "security_groups": ["sg-1"],
                                                    "subnets": ["subnet-1", "subnet-2"]}]}

        def task(before_containers, after_containers, volume=None):
            state = {"cpu": "512", "requires_compatibilities": ["FARGATE"], "enable_fault_injection": False,
                     "runtime_platform": [{"cpu_architecture": "X86_64", "operating_system_family": "LINUX"}],
                     "arn": "arn:1", "revision": 2, "family": "family"}
            unknown = {"arn": True, "arn_without_revision": True, "id": True, "revision": True,
                       "enable_fault_injection": True, "requires_compatibilities": [False], "runtime_platform": [{}]}
            before = {**state, "container_definitions": qa_release.json.dumps(before_containers)}
            after = {**state, "container_definitions": qa_release.json.dumps(after_containers),
                     "enable_fault_injection": None, "arn": None, "revision": None}
            if volume:
                before["volume"] = [{**nested, "configure_at_launch": False, "host_path": "", "name": volume}]
                after["volume"] = [{**nested, "host_path": "", "name": volume}]
                unknown["volume"] = [{**nested, "configure_at_launch": True}]
            return {"actions": ["create", "delete"], "before": before, "after": after, "after_unknown": unknown}

        def service():
            return {"actions": ["update"], "before": deepcopy(service_state),
                    "after": {**deepcopy(service_state), "task_definition": None},
                    "after_unknown": deepcopy(service_unknown)}

        live = lambda name, value, **extra: {"name": name, "image": image(name, value), "cpu": 0, "systemControls": [],
                                             "volumesFrom": [], **extra}
        rendered = lambda name, value, **extra: {"name": name, "image": image(name, value), **extra}
        port = {"portMappings": [{"containerPort": 8080, "hostPort": 8080, "protocol": "tcp"}]}
        rows = {
            'aws_ecs_task_definition.qa_identity["live"]': task(
                [live("identity-service", "sha256:" + "a" * 64, **port) | {"name": "identity"}],
                [rendered("identity-service", digest["identity-service"],
                          portMappings=[{"containerPort": 8080, "protocol": "tcp"}]) | {"name": "identity"}], "rds-ca"),
            'aws_ecs_service.qa_identity["live"]': service(),
            "module.reports_ecs_intermediary[0].aws_ecs_task_definition.this": task(
                [live("reports-service", "sha256:" + "b" * 64) | {"name": "reports"}],
                [rendered("reports-service", digest["reports-service"]) | {"name": "reports"}], "storage-identity"),
            "module.reports_ecs_intermediary[0].aws_ecs_service.this": service(),
        }
        for name in ("search", "analytics"):
            env = [{"name": f"{name.upper()}_CONSUMER_ENABLED", "value": "false"},
                   {"name": "KAFKA_BOOTSTRAP_SERVERS", "value": "10.10.10.10:9092"}]
            tls_env = [{"name": key, "value": value} for key, value in
                       {f"{name.upper()}_CONSUMER_ENABLED": "false", **qa_release.KAFKA_TLS_ENVIRONMENT}.items()]
            secrets = [{"name": key, "valueFrom": value} for key, value in qa_release.kafka_tls_secrets(name).items()]
            module = f'module.projection_ecs["{name}"].'
            rows[module + "aws_ecs_task_definition.this"] = task(
                [{"name": name, "image": image(f"{name}-service", "sha256:" + "c" * 64), "environment": env,
                  "mountPoints": []}],
                [{"name": name, "image": image(f"{name}-service", digest[f"{name}-service"]), "environment": tls_env,
                  "secrets": secrets}])
            rows[module + "aws_ecs_service.this"] = service()
            for rule in ('aws_vpc_security_group_egress_rule.task_to_data["kafka"]',
                         'aws_vpc_security_group_ingress_rule.data_from_task["kafka"]'):
                rows[module + rule] = {"actions": ["update"], "before": {"from_port": 9092, "to_port": 9092},
                                       "after": {"from_port": 9094, "to_port": 9094}, "after_unknown": {}}
        plan = {"complete": True, "errored": False,
                "resource_changes": [{"address": a, "mode": "managed", "change": c} for a, c in rows.items()]}
        self.assertEqual(len(qa_release.validate(deepcopy(plan), manifest)), len(rows))

        # The approved Reports runtime setting may be added with its exact value, and nothing else.
        reports = "module.reports_ecs_intermediary[0].aws_ecs_task_definition.this"
        host = qa_release.APPROVED_ENVIRONMENT["reports-service"]["REPORTS_STORAGE_BROKER_SIGNING_HOST"]

        def with_environment(address, environment):
            altered = deepcopy(rows)
            containers = qa_release.json.loads(altered[address]["after"]["container_definitions"])
            containers[0]["environment"] = environment
            altered[address]["after"]["container_definitions"] = qa_release.json.dumps(containers)
            return {**plan, "resource_changes": [{"address": a, "mode": "managed", "change": c}
                                                 for a, c in altered.items()]}

        signing = {"name": "REPORTS_STORAGE_BROKER_SIGNING_HOST", "value": host}
        self.assertEqual(len(qa_release.validate(with_environment(reports, [signing]), manifest)), len(rows))
        for label, address, environment in (
                ("other host", reports, [{**signing, "value": "evil.s3.us-east-1.amazonaws.com"}]),
                ("extra setting", reports, [signing, {"name": "REPORTS_DEBUG", "value": "true"}]),
                ("other service", identity_address := 'aws_ecs_task_definition.qa_identity["live"]', [signing])):
            with self.subTest(label), self.assertRaises(ValueError):
                qa_release.validate(with_environment(address, environment), manifest)

        # A stopped create_before_destroy apply leaves previous revisions deposed (observed in QA).
        def with_deposed(address, **override):
            before = {"family": "family", "revision": 1, "cpu": "512", "container_definitions": "[]", **override}
            return {**plan, "resource_changes": plan["resource_changes"] + [
                {"address": address, "mode": "managed", "deposed": "00000001",
                 "change": {"actions": ["delete"], "before": before, "after": None, "after_unknown": {}}}]}

        search = 'module.projection_ecs["search"].aws_ecs_task_definition.this'
        self.assertEqual(len(qa_release.validate(with_deposed(reports), manifest)), len(rows))
        self.assertEqual(len(qa_release.validate(with_deposed(search), manifest)), len(rows))
        for label, broken in (
                ("other family", with_deposed(reports, family="other")),
                ("current revision", with_deposed(reports, revision=2)),
                ("service", with_deposed("module.reports_ecs_intermediary[0].aws_ecs_service.this")),
                ("unrelated", with_deposed("aws_ecs_task_definition.unrelated")),
                ("not deleted", {**plan, "resource_changes": plan["resource_changes"] + [
                    {"address": reports, "mode": "managed", "deposed": "00000001",
                     "change": {"actions": ["update"], "before": {"family": "family", "revision": 1},
                                "after": {"family": "family"}}}]})):
            with self.subTest(label), self.assertRaises(ValueError):
                qa_release.validate(broken, manifest)

        # The geocoding path may be added to the two Reports listener rules, and nothing else.
        def rule(paths, host=True, **extra):
            empty = {"host_header": [], "http_header": [], "http_request_method": [], "path_pattern": [],
                     "query_string": [], "source_ip": []}
            conditions = [{**empty, "path_pattern": [{"values": paths}]}]
            if host:
                conditions.insert(0, {**empty, "host_header": [{"values": ["qa.huellamap.dynv6.net"]}]})
            return {"priority": 241, "listener_arn": "arn:listener", "condition": conditions, **extra}

        def with_routes(before_paths, after_paths, host=True, **after_extra):
            routes = [{"address": address, "mode": "managed", "change": {
                "actions": ["update"], "before": rule(before_paths, host="public" in address),
                "after": rule(after_paths, host=host and "public" in address, **after_extra), "after_unknown": {}}}
                for address in qa_release.REPORTS_ROUTE_RULES]
            return {**plan, "resource_changes": plan["resource_changes"] + routes}

        current = ["/api/reports", "/api/reports/*"]
        self.assertEqual(len(qa_release.validate(with_routes(current, current + ["/api/geocoding/*"]), manifest)),
                         len(rows) + 2)
        for label, broken in (
                ("other path", with_routes(current, current + ["/api/admin/*"])),
                ("geocoding and another path", with_routes(current, current + ["/api/geocoding/*", "/*"])),
                ("removed path", with_routes(current, ["/api/reports", "/api/geocoding/*"])),
                ("host dropped", with_routes(current, current + ["/api/geocoding/*"], host=False)),
                ("priority", with_routes(current, current + ["/api/geocoding/*"], priority=1))):
            with self.subTest(label), self.assertRaises(ValueError):
                qa_release.validate(broken, manifest)

        identity = identity_address
        mutations = {
            "fault injection was on": lambda r: r[identity]["before"].update(enable_fault_injection=True),
            "fault injection configured": lambda r: r[identity]["after"].update(enable_fault_injection=True),
            "volume configured at launch": lambda r: r[identity]["before"]["volume"][0].update(configure_at_launch=True),
            "volume host path": lambda r: r[identity]["after"]["volume"][0].update(host_path="/data"),
            "volume renamed": lambda r: r[identity]["after"]["volume"][0].update(name="other"),
            "volume added": lambda r: r[identity]["after"]["volume"].append({**nested, "host_path": "", "name": "x"}),
            "compatibilities unknown": lambda r: r[identity]["after_unknown"].update(requires_compatibilities=[True]),
            "compatibilities": lambda r: r[identity]["after"].update(requires_compatibilities=["EC2"]),
            "runtime platform": lambda r: r[identity]["after"].update(runtime_platform=[{"cpu_architecture": "ARM64"}]),
            "subnet unknown": lambda r: r['aws_ecs_service.qa_identity["live"]']["after_unknown"].update(
                network_configuration=[{"security_groups": [False], "subnets": [True, False]}]),
            "public ip": lambda r: r['aws_ecs_service.qa_identity["live"]']["after"]["network_configuration"][0].update(
                assign_public_ip=False),
            "projection mount": lambda r: r['module.projection_ecs["search"].aws_ecs_task_definition.this']["after"].update(
                container_definitions=r['module.projection_ecs["search"].aws_ecs_task_definition.this']["after"]
                ["container_definitions"].replace('"secrets"', '"mountPoints": [{"sourceVolume": "x"}], "secrets"')),
            "kafka plaintext port": lambda r: r['module.projection_ecs["search"].'
                                                'aws_vpc_security_group_ingress_rule.data_from_task["kafka"]']["after"].update(
                from_port=9092, to_port=9094),
        }
        for label, mutate in mutations.items():
            altered = deepcopy(rows)
            mutate(altered)
            broken = {**plan, "resource_changes": [{"address": a, "mode": "managed", "change": c}
                                                   for a, c in altered.items()]}
            with self.subTest(label), self.assertRaises(ValueError):
                qa_release.validate(broken, manifest)

    def test_projection_kafka_tls_is_the_only_approved_projection_change(self):
        manifest = {"environment": "qa", "services": [
            {"name": service, "repository": f"huellamap/{service}", "digest": "sha256:" + "a" * 64}
            for service in qa_release.BINDINGS
        ]}
        rows = []
        for service, (task, ecs, container) in qa_release.BINDINGS.items():
            same = [{"name": container, "image": qa_release.images(manifest)[service]}]
            definition = {"container_definitions": qa_release.json.dumps(same)}
            rows += [{"address": task, "mode": "managed", "change": {"actions": ["no-op"],
                      "before": definition, "after": definition}},
                     {"address": ecs, "mode": "managed", "change": {"actions": ["no-op"]}}]
        module = 'module.projection_ecs["search"].'
        env = [{"name": "SEARCH_CONSUMER_ENABLED", "value": "false"},
               {"name": "KAFKA_BOOTSTRAP_SERVERS", "value": "10.10.10.10:9092"}]
        before = [{"name": "search", "image": "repo@sha256:" + "c" * 64, "environment": env,
                   "secrets": [{"name": "SEARCH_DB_PASSWORD", "valueFrom": "db"}]}]
        after = deepcopy(before)
        after[0]["environment"] = [env[0]] + [{"name": k, "value": v} for k, v in qa_release.KAFKA_TLS_ENVIRONMENT.items()]
        after[0]["secrets"] += [{"name": k, "valueFrom": v} for k, v in qa_release.kafka_tls_secrets("search").items()]
        rows += [
            {"address": module + "aws_ecs_task_definition.this", "mode": "managed", "change": {
                "actions": ["create", "delete"], "before": {"container_definitions": qa_release.json.dumps(before)},
                "after": {"container_definitions": qa_release.json.dumps(after)}}},
            {"address": module + "aws_ecs_service.this", "mode": "managed", "change": {
                "actions": ["update"], "before": {"task_definition": "old", "desired_count": 1},
                "after": {"task_definition": None, "desired_count": 1}, "after_unknown": {"task_definition": True}}},
            {"address": module + 'aws_vpc_security_group_egress_rule.task_to_data["kafka"]', "mode": "managed",
             "change": {"actions": ["update"], "before": {"from_port": 9092, "to_port": 9092},
                        "after": {"from_port": 9094, "to_port": 9094}}},
        ]
        plan = {"complete": True, "errored": False, "resource_changes": rows}
        self.assertEqual(len(qa_release.validate(plan, manifest)), 3)
        for mutation in ("consumer_enabled", "image", "extra_secret", "other_port", "scale"):
            altered = deepcopy(plan)
            records = altered["resource_changes"]
            definition = qa_release.json.loads(records[4]["change"]["after"]["container_definitions"])
            if mutation == "consumer_enabled":
                definition[0]["environment"][0]["value"] = "true"
            elif mutation == "image":
                definition[0]["image"] = "repo@sha256:" + "d" * 64
            elif mutation == "extra_secret":
                definition[0]["secrets"].append({"name": "OTHER", "valueFrom": "x"})
            elif mutation == "other_port":
                records[6]["change"]["after"] = {"from_port": 0, "to_port": 65535}
            else:
                records[5]["change"]["after"]["desired_count"] = 2
            records[4]["change"]["after"]["container_definitions"] = qa_release.json.dumps(definition)
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                qa_release.validate(altered, manifest)
        # A new projection image is accepted only as the candidate-verified digest of this release.
        tested = "sha256:" + "e" * 64
        released = dict(manifest, projections=[
            {"name": "search-service", "repository": "huellamap/search-service", "digest": tested}])
        for image, accepted in ((f"{qa_release.REGISTRY}/huellamap/search-service@{tested}", True),
                                (f"{qa_release.REGISTRY}/huellamap/search-service@sha256:{'d' * 64}", False)):
            altered = deepcopy(plan)
            definition = qa_release.json.loads(altered["resource_changes"][4]["change"]["after"]["container_definitions"])
            definition[0]["image"] = image
            altered["resource_changes"][4]["change"]["after"]["container_definitions"] = qa_release.json.dumps(definition)
            with self.subTest(image=image):
                if accepted:
                    self.assertEqual(len(qa_release.validate(altered, released)), 3)
                else:
                    with self.assertRaises(ValueError):
                        qa_release.validate(altered, released)
                    with self.assertRaises(ValueError):
                        qa_release.validate(altered, manifest)

    def test_bootstrap_plan_allows_creates_but_not_destruction(self):
        manifest = {"environment": "qa", "services": [
            {"name": service, "repository": f"huellamap/{service}", "digest": "sha256:" + "a" * 64}
            for service in qa_release.BINDINGS
        ]}
        images = qa_release.images(manifest)
        reports = "module.reports_ecs_intermediary[0].aws_ecs_task_definition.this"
        service = "module.reports_ecs_intermediary[0].aws_ecs_service.this"
        identity = 'aws_ecs_task_definition.qa_identity["live"]'
        plan = {"complete": True, "errored": False, "resource_changes": [
            {"address": reports, "mode": "managed", "change": {
                "actions": ["create"], "before": None,
                "after": {"container_definitions": qa_release.json.dumps(
                    [{"name": "reports", "image": images["reports-service"]}])}}},
            {"address": service, "mode": "managed", "change": {
                "actions": ["create"], "before": None, "after": {"desired_count": 0}}},
            {"address": identity, "mode": "managed", "change": {
                "actions": ["create"], "before": None,
                "after": {"container_definitions": qa_release.json.dumps(
                    [{"name": "identity", "image": images["identity-service"]}])}}},
        ]}
        self.assertEqual(qa_release.validate_bootstrap(plan, manifest), sorted([reports, service, identity]))
        for action in (["delete"], ["create", "delete"]):
            altered = deepcopy(plan)
            altered["resource_changes"][1]["change"]["actions"] = action
            with self.subTest(action=action), self.assertRaises(ValueError):
                qa_release.validate_bootstrap(altered, manifest)
        altered = deepcopy(plan)
        altered["resource_changes"][0]["change"]["after"]["container_definitions"] = qa_release.json.dumps(
            [{"name": "reports", "image": "repo@sha256:" + "0" * 64}])
        with self.assertRaises(ValueError):
            qa_release.validate_bootstrap(altered, manifest)
        altered = deepcopy(plan)
        altered["resource_changes"][1]["change"]["after"]["desired_count"] = 1
        with self.assertRaises(ValueError):
            qa_release.validate_bootstrap(altered, manifest)
        altered = deepcopy(plan)
        altered["resource_changes"][2]["change"]["after"]["container_definitions"] = qa_release.json.dumps(
            [{"name": "identity", "image": "repo@sha256:" + "0" * 64}])
        with self.assertRaises(ValueError):
            qa_release.validate_bootstrap(altered, manifest)

    def test_plan_refuses_unapproved_and_destructive_actions(self):
        row = {"address": "example", "mode": "managed", "change": {"actions": ["update"]}}
        self.assertTrue(terraform.unauthorized({"resource_changes": [row]}, {}))
        self.assertFalse(terraform.unauthorized({"resource_changes": [row]}, {"example": ["update"]}))
        row["change"]["actions"] = ["delete", "create"]
        self.assertTrue(terraform.unauthorized({"resource_changes": [row]}, {"example": ["delete", "create"]}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
