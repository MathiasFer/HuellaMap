#!/usr/bin/env python3
"""Unit tests for the durable RDS activation publisher's override validation."""

import importlib.util
from pathlib import Path
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "activate-rds-ec2-runtime.py"
spec = importlib.util.spec_from_file_location("activate_rds_ec2_runtime", SCRIPT)
publisher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publisher)

CA_SHA = "a" * 64


def override(service, role, *, url=None, user=None, password=None, ca=None, cutover_extras=True):
    if service == "identity-service":
        url_key, user_key, password_key = "KC_DB_URL", "KC_DB_USERNAME", "KC_DB_PASSWORD"
        prefix = "HM36_RDS_IDENTITY_SERVICE"
        pool = "KC_DB_POOL_SIZE"
    else:
        url_key, user_key, password_key = "REPORTS_DB_URL", "REPORTS_DB_USER", "REPORTS_DB_PASSWORD"
        prefix = "HM36_RDS_REPORTS_SERVICE"
        pool = "REPORTS_DB_POOL_SIZE"
    environment = {
        url_key: url or (
            f"jdbc:postgresql://rds.example.us-east-1.rds.amazonaws.com:5432/{role}"
            "?sslmode=verify-full&sslrootcert=/run/huellamap/rds-ca.pem&connectTimeout=5"
        ),
        user_key: user or role,
        password_key: password or (
            "${" + prefix + "_DB_PASSWORD:?pass the service-specific SecureString to Compose}"
        ),
        pool: "10",
    }
    if service == "reports-service" and cutover_extras:
        environment.update({
            "SPRING_FLYWAY_ENABLED": "false",
            "N8N_ENABLED": "false",
            "HUELLAMAP_EVENTS_ENABLED": "false",
        })
    return {
        "services": {
            service: {
                "environment": environment,
                "volumes": [{
                    "type": "bind",
                    "source": "${" + prefix + "_CA_FILE:?stage the RDS CA bundle}",
                    "target": "/run/huellamap/rds-ca.pem",
                    "read_only": True,
                }],
            },
        },
    }


class ValidateOverrideTests(unittest.TestCase):
    def test_pilot_identity_override_is_accepted(self):
        publisher.validate_override(
            "identity-service", "pilot",
            override("identity-service", "keycloak_pilot"), CA_SHA,
        )

    def test_cutover_reports_override_is_accepted(self):
        publisher.validate_override(
            "reports-service", "cutover",
            override("reports-service", "reports"), CA_SHA,
        )

    def test_cutover_reports_requires_suspended_work(self):
        with self.assertRaises(SystemExit):
            publisher.validate_override(
                "reports-service", "cutover",
                override("reports-service", "reports", cutover_extras=False), CA_SHA,
            )

    def test_url_query_does_not_hide_the_target_database(self):
        with self.assertRaises(SystemExit):
            publisher.validate_override(
                "identity-service", "pilot",
                override(
                    "identity-service", "keycloak_pilot",
                    url="jdbc:postgresql://rds.example:5432/keycloak?sslmode=verify-full"
                        "&sslrootcert=/run/huellamap/rds-ca.pem",
                ),
                CA_SHA,
            )

    def test_non_service_specific_password_placeholder_is_rejected(self):
        with self.assertRaises(SystemExit):
            publisher.validate_override(
                "identity-service", "pilot",
                override(
                    "identity-service", "keycloak_pilot",
                    password="${HM36_RDS_DB_PASSWORD:?pass the service-specific SecureString to Compose}",
                ),
                CA_SHA,
            )

    def test_malformed_ca_fingerprint_is_rejected(self):
        with self.assertRaises(SystemExit):
            publisher.validate_override(
                "identity-service", "pilot",
                override("identity-service", "keycloak_pilot"), "not-a-fingerprint",
            )

    def test_wrong_service_block_is_rejected(self):
        with self.assertRaises(SystemExit):
            publisher.validate_override(
                "identity-service", "pilot",
                override("reports-service", "reports"), CA_SHA,
            )


if __name__ == "__main__":
    unittest.main()
