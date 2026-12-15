#!/usr/bin/env python3
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "run_reports_ecs_task", ROOT / "scripts" / "run-reports-ecs-task.py")
MIGRATION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MIGRATION)

DIGEST = "sha256:" + "a" * 64
MANIFEST = {
    "environment": "qa",
    "services": [{
        "name": "reports-service",
        "repository": "huellamap/reports-service",
        "digest": DIGEST,
    }],
}
TASK = {
    "family": "huellamap-qa-reports",
    "networkMode": "awsvpc",
    "requiresCompatibilities": ["FARGATE"],
    "cpu": "512",
    "memory": "2048",
    "executionRoleArn": "arn:aws:iam::485209667102:role/LabRole",
    "containerDefinitions": [
        {
            "name": "reports",
            "image": "485209667102.dkr.ecr.us-east-1.amazonaws.com/huellamap/reports-service@sha256:" + "b" * 64,
            "essential": True,
            "user": "10001:10001",
            "portMappings": [{"containerPort": 8080, "protocol": "tcp"}],
            "environment": [
                {"name": "REPORTS_DB_URL", "value": "jdbc:postgresql://db/reports?sslmode=verify-full"},
                {"name": "REPORTS_DB_USER", "value": "reports"},
                {"name": "REPORTS_RDS_CA_SHA256", "value": "c" * 64},
            ],
            "secrets": [
                {"name": "REPORTS_DB_PASSWORD", "valueFrom": "arn:secret"},
                {"name": "BROKER_CLIENT_P12", "valueFrom": "arn:broker"},
            ],
            "logConfiguration": {"logDriver": "awslogs"},
        },
        {"name": "identity-renewer", "image": "renewer", "essential": True},
    ],
}


class ReportsMigrationTest(unittest.TestCase):
    def test_approved_image_uses_the_manifest_digest(self):
        self.assertEqual(
            MIGRATION.approved_image(MANIFEST, "485209667102", "us-east-1"),
            "485209667102.dkr.ecr.us-east-1.amazonaws.com/"
            "huellamap/reports-service@" + DIGEST)

    def test_production_migration_resolves_only_the_production_registry_digest(self):
        digest = "sha256:" + "a" * 64
        manifest = {"environment": "prod", "services": [
            {"name": "reports-service", "repository": "huellamap/reports-service", "digest": digest}
        ]}
        expected = "222222222222.dkr.ecr.us-east-1.amazonaws.com/huellamap/reports-service@" + digest
        self.assertEqual(MIGRATION.approved_image(manifest, "222222222222", "us-east-1", "prod"), expected)
        with self.assertRaises(ValueError):
            MIGRATION.approved_image(manifest, "111111111111", "us-east-1")

    def test_approved_image_rejects_a_missing_reports_service(self):
        with self.assertRaisesRegex(ValueError, "exactly one reports-service"):
            MIGRATION.approved_image({"environment": "qa", "services": []},
                                     "485209667102", "us-east-1")

    def test_ephemeral_task_definition_has_no_sidecars_or_ports(self):
        payload = MIGRATION.task_definition_payload(TASK, "image@" + DIGEST, "migrate")
        containers = payload["containerDefinitions"]
        self.assertEqual([container["name"] for container in containers], ["reports"])
        self.assertNotIn("portMappings", containers[0])
        self.assertEqual(containers[0]["image"], "image@" + DIGEST)
        self.assertEqual(containers[0]["entryPoint"], ["/bin/sh", "-ec"])
        self.assertTrue(containers[0]["command"][0].startswith("set -eu"))
        environment = {item["name"]: item["value"] for item in containers[0]["environment"]}
        self.assertEqual(environment["REPORTS_MIGRATE_MODE"], "migrate")
        self.assertEqual([item["name"] for item in containers[0]["secrets"]],
                         ["REPORTS_DB_PASSWORD"])
        self.assertEqual(payload["family"], "huellamap-qa-reports-migration")

    def test_unchanged_image_is_a_no_op(self):
        args = mock.Mock(mode="migrate", cluster="cluster", service="reports", timeout=1, bootstrap=False)
        with mock.patch.object(MIGRATION, "describe_service", return_value={"taskDefinition": "arn:td"}), \
                mock.patch.object(MIGRATION, "current_image", return_value="image@" + DIGEST), \
                mock.patch.object(MIGRATION, "register_task") as register:
            self.assertEqual(MIGRATION.migrate(args, MANIFEST, "image@" + DIGEST), 0)
        register.assert_not_called()

    def test_missing_service_is_allowed_for_a_fresh_bootstrap(self):
        args = mock.Mock(mode="migrate", cluster="cluster", service="reports",
                         timeout=1, bootstrap=True)
        with mock.patch.object(MIGRATION, "describe_service",
                               side_effect=MIGRATION.ServiceMissing("missing")):
            self.assertEqual(MIGRATION.migrate(args, MANIFEST, "image@" + DIGEST), 0)

    def test_missing_service_still_blocks_a_normal_release(self):
        args = mock.Mock(mode="migrate", cluster="cluster", service="reports",
                         timeout=1, bootstrap=False)
        with mock.patch.object(MIGRATION, "describe_service",
                               side_effect=MIGRATION.ServiceMissing("missing")):
            with self.assertRaises(MIGRATION.ServiceMissing):
                MIGRATION.migrate(args, MANIFEST, "image@" + DIGEST)

    def test_bootstrap_existing_service_migrates_before_scaling_up(self):
        args = mock.Mock(mode="migrate", cluster="cluster", service="reports",
                         timeout=1, bootstrap=True)
        service = {
            "taskDefinition": "arn:td",
            "desiredCount": 0,
            "networkConfiguration": {"awsvpcConfiguration": {"subnets": ["subnet-1"]}},
        }
        with mock.patch.object(MIGRATION, "describe_service", return_value=service), \
                mock.patch.object(MIGRATION, "current_image", return_value="image@" + DIGEST), \
                mock.patch.object(MIGRATION, "wait_for_service"), \
                mock.patch.object(MIGRATION, "describe_task_definition", return_value=TASK), \
                mock.patch.object(MIGRATION, "register_task", return_value="arn:registered"), \
                mock.patch.object(MIGRATION, "run_task", return_value="arn:task") as run, \
                mock.patch.object(MIGRATION, "wait_for_task", return_value={"containers": [
                    {"name": "reports", "exitCode": 0}]}), \
                mock.patch.object(MIGRATION, "aws"):
            self.assertEqual(MIGRATION.migrate(args, MANIFEST, "image@" + DIGEST), 0)
        run.assert_called_once()

    def test_bootstrap_rejects_an_already_running_service(self):
        args = mock.Mock(mode="migrate", cluster="cluster", service="reports",
                         timeout=1, bootstrap=True)
        with mock.patch.object(MIGRATION, "describe_service",
                               return_value={"desiredCount": 1, "taskDefinition": "arn:td"}):
            with self.assertRaisesRegex(RuntimeError, "desired_count=0"):
                MIGRATION.migrate(args, MANIFEST, "image@" + DIGEST)

    def test_changed_image_runs_and_deregisters_the_task(self):
        args = mock.Mock(mode="migrate", cluster="cluster", service="reports", timeout=1, bootstrap=False)
        service = {
            "taskDefinition": "arn:td",
            "networkConfiguration": {"awsvpcConfiguration": {"subnets": ["subnet-1"]}},
        }
        with mock.patch.object(MIGRATION, "describe_service", return_value=service), \
                mock.patch.object(MIGRATION, "current_image", return_value="old@" + "0" * 71), \
                mock.patch.object(MIGRATION, "wait_for_service"), \
                mock.patch.object(MIGRATION, "describe_task_definition", return_value=TASK), \
                mock.patch.object(MIGRATION, "register_task", return_value="arn:registered") as register, \
                mock.patch.object(MIGRATION, "run_task", return_value="arn:task") as run, \
                mock.patch.object(MIGRATION, "wait_for_task", return_value={"containers": [
                    {"name": "reports", "exitCode": 0}]}), \
                mock.patch.object(MIGRATION, "aws") as aws:
            self.assertEqual(MIGRATION.migrate(args, MANIFEST, "image@" + DIGEST), 0)
        self.assertEqual(register.call_args.args[0]["containerDefinitions"][0]["image"],
                         "image@" + DIGEST)
        run.assert_called_once()
        aws.assert_called_once_with("ecs", "deregister-task-definition",
                                    "--task-definition", "arn:registered")

    def test_schema_ahead_blocks_the_rollback(self):
        args = mock.Mock(mode="check-rollback", cluster="cluster", service="reports", timeout=1, bootstrap=False)
        service = {"taskDefinition": "arn:td",
                   "networkConfiguration": {"awsvpcConfiguration": {"subnets": ["subnet-1"]}}}
        with mock.patch.object(MIGRATION, "describe_service", return_value=service), \
                mock.patch.object(MIGRATION, "current_image", return_value="old@" + "0" * 71), \
                mock.patch.object(MIGRATION, "wait_for_service"), \
                mock.patch.object(MIGRATION, "describe_task_definition", return_value=TASK), \
                mock.patch.object(MIGRATION, "register_task", return_value="arn:registered"), \
                mock.patch.object(MIGRATION, "run_task", return_value="arn:task"), \
                mock.patch.object(MIGRATION, "wait_for_task", return_value={"containers": [
                    {"name": "reports", "exitCode": 3}]}), \
                mock.patch.object(MIGRATION, "aws"):
            self.assertEqual(MIGRATION.migrate(args, MANIFEST, "image@" + DIGEST), 3)

    def test_schema_ahead_blocks_a_forward_release(self):
        args = mock.Mock(mode="migrate", cluster="cluster", service="reports", timeout=1, bootstrap=False)
        service = {"taskDefinition": "arn:td",
                   "networkConfiguration": {"awsvpcConfiguration": {"subnets": ["subnet-1"]}}}
        with mock.patch.object(MIGRATION, "describe_service", return_value=service), \
                mock.patch.object(MIGRATION, "current_image", return_value="old@" + "0" * 71), \
                mock.patch.object(MIGRATION, "wait_for_service"), \
                mock.patch.object(MIGRATION, "describe_task_definition", return_value=TASK), \
                mock.patch.object(MIGRATION, "register_task", return_value="arn:registered"), \
                mock.patch.object(MIGRATION, "run_task", return_value="arn:task"), \
                mock.patch.object(MIGRATION, "wait_for_task", return_value={"containers": [
                    {"name": "reports", "exitCode": 3}]}), \
                mock.patch.object(MIGRATION, "aws"):
            self.assertEqual(MIGRATION.migrate(args, MANIFEST, "image@" + DIGEST), 3)

    def test_wait_for_task_rejects_an_empty_response(self):
        with mock.patch.object(MIGRATION, "aws_json", return_value={"tasks": []}):
            with self.assertRaisesRegex(ValueError, "Could not describe"):
                MIGRATION.wait_for_task("cluster", "arn:task", 1)

    def test_failed_task_blocks_the_release(self):
        args = mock.Mock(mode="migrate", cluster="cluster", service="reports", timeout=1, bootstrap=False)
        service = {"taskDefinition": "arn:td",
                   "networkConfiguration": {"awsvpcConfiguration": {"subnets": ["subnet-1"]}}}
        with mock.patch.object(MIGRATION, "describe_service", return_value=service), \
                mock.patch.object(MIGRATION, "current_image", return_value="old@" + "0" * 71), \
                mock.patch.object(MIGRATION, "wait_for_service"), \
                mock.patch.object(MIGRATION, "describe_task_definition", return_value=TASK), \
                mock.patch.object(MIGRATION, "register_task", return_value="arn:registered"), \
                mock.patch.object(MIGRATION, "run_task", return_value="arn:task"), \
                mock.patch.object(MIGRATION, "wait_for_task", return_value={"containers": [
                    {"name": "reports", "exitCode": 1}]}), \
                mock.patch.object(MIGRATION, "aws"):
            self.assertEqual(MIGRATION.migrate(args, MANIFEST, "image@" + DIGEST), 1)

    def test_complete_run_task_command(self):
        network = {"awsvpcConfiguration": {
            "subnets": ["subnet-1", "subnet-2"], "securityGroups": ["sg-1"], "assignPublicIp": "ENABLED"}}
        answers = {
            "describe-services": {"services": [{"taskDefinition": "arn:td", "desiredCount": 0, "runningCount": 0,
                                                "pendingCount": 0, "networkConfiguration": network}]},
            "describe-task-definition": {"taskDefinition": TASK},
            "register-task-definition": {"taskDefinition": {"taskDefinitionArn": "arn:migration"}},
            "run-task": {"tasks": [{"taskArn": "arn:task"}], "failures": []},
            "describe-tasks": {"tasks": [{"lastStatus": "STOPPED", "containers": [{"name": "reports", "exitCode": 0}]}]},
            "deregister-task-definition": {},
        }
        commands = []

        def run(command, **_options):
            commands.append(command)
            return mock.Mock(stdout=json.dumps(answers[command[2]]))

        args = mock.Mock(mode="migrate", cluster="cluster", service="reports", timeout=1, bootstrap=True)
        with mock.patch.object(MIGRATION.subprocess, "run", run):
            self.assertEqual(MIGRATION.migrate(args, None, "image@" + DIGEST), 0)
        command = next(command for command in commands if command[2] == "run-task")
        position = command.index("--network-configuration") + 1
        self.assertEqual(json.loads(command[position]), network)
        self.assertEqual(command[1:position] + command[position + 1:], [
            "ecs", "run-task", "--cluster", "cluster", "--task-definition", "arn:migration", "--count", "1",
            "--launch-type", "FARGATE", "--network-configuration", "--started-by", "reports-migration", "--output", "json"])


if __name__ == "__main__":
    unittest.main()
