#!/usr/bin/env python3
"""Contract tests for the deterministic QA demo seed generator."""

import argparse
import datetime as dt
import importlib.util
import json
from pathlib import Path
import unittest
import zlib


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "seed-qa-demo.py"
SPEC = importlib.util.spec_from_file_location("seed_qa_demo", SCRIPT)
SEED = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SEED)
ANCHOR = dt.date(2026, 6, 15)


def guard_namespace(**overrides):
    values = {
        "execute": True,
        "environment": "local",
        "db_name": "reports",
        "db_host": "127.0.0.1",
        "psql_container": "",
        "photos": "s3",
        "s3_endpoint": "http://127.0.0.1:8333",
        "s3_bucket": "huellamap-reports-local",
        "confirm_qa": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


class SeedModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reports = SEED.build_reports(ANCHOR, "qa-demo-v1")
        cls.summary = SEED.summary(cls.reports, ANCHOR)

    def test_deterministic_ids_and_content(self):
        again = SEED.build_reports(ANCHOR, "qa-demo-v1")
        self.assertEqual([r["id"] for r in self.reports], [r["id"] for r in again])
        self.assertEqual([r["description"] for r in self.reports], [r["description"] for r in again])
        self.assertEqual([r["created_at"] for r in self.reports], [r["created_at"] for r in again])

    def test_counts_and_enums(self):
        self.assertEqual(len(self.reports), 100)
        self.assertEqual(len({r["slug"] for r in self.reports}), 100)
        self.assertEqual(self.summary["types"], {"LOST": 25, "SIGHTED": 25, "FOUND": 25, "ADOPTION": 25})
        self.assertEqual(self.summary["statuses"], {"PUBLISHED": 60, "CLOSED": 30, "REMOVED": 10})
        self.assertEqual(self.summary["users"], 12)
        self.assertEqual(self.summary["images"], 50)
        self.assertEqual(self.summary["public_images"], 15)
        for report in self.reports:
            self.assertIn(report["type"], SEED.TYPES)
            self.assertIn(report["species"], SEED.SPECIES)
            self.assertIn(report["sex"], SEED.SEXES)
            self.assertIn(report["status"], ("PUBLISHED", "CLOSED", "REMOVED"))
            self.assertTrue(1 <= len(report["colors"]) <= 5)
            self.assertIn("QA-DEMO", report["description"])
            self.assertIsInstance(report["breed"], (str, type(None)))

    def test_status_closure_and_validity_consistency(self):
        for report in self.reports:
            self.assertGreater(report["valid_until"], report["created_at"])
            if report["status"] == "PUBLISHED":
                self.assertIsNone(report["closure_reason"])
                self.assertEqual(report["version"], 0)
            else:
                self.assertIn(report["closure_reason"], ("REUNITED", "ADOPTED", "EXPIRED", "REMOVED"))
                self.assertGreater(report["updated_at"], report["created_at"])
                self.assertEqual(report["version"], 1)

    def test_locations_and_radius_probes(self):
        without_coordinates = [r for r in self.reports if r["latitude"] is None]
        self.assertEqual(len(without_coordinates), 5)
        expected = {
            60: (0.3, 100), 61: (0.7, 140), 62: (0.9, 160), 63: (1.5, 200),
            64: (2.5, 300), 65: (4.0, 400), 70: (4.8, 450), 71: (6.0, 500),
            72: (8.0, 600), 73: (9.5, 700), 74: (12.0, 900), 75: (15.0, 1100),
        }
        distances = SEED.radius_distances(self.reports, ANCHOR)
        for index, (target_km, tolerance_m) in expected.items():
            distance = distances[self.reports[index]["id"]]
            self.assertAlmostEqual(distance / 1000, target_km, delta=tolerance_m / 1000)
        self.assertEqual(self.summary["radius_counts"][1000], 7)
        self.assertEqual(self.summary["radius_counts"][5000], 27)
        self.assertEqual(self.summary["radius_counts"][10000], 37)
        self.assertLessEqual(self.summary["radius_counts"][1000], self.summary["radius_counts"][5000])

    def test_analytics_above_and_below_privacy_threshold(self):
        analytics = self.summary["analytics"]
        self.assertTrue(analytics["above_k5"])
        self.assertTrue(analytics["below_k5"])
        self.assertTrue(all(item["count"] >= 5 for item in analytics["above_k5"]))
        self.assertTrue(all(item["count"] < 5 for item in analytics["below_k5"]))
        self.assertLess(analytics["small_localities"].get("La Tola", 99), 5)
        self.assertEqual(analytics["complete_months"], ["2026-02", "2026-03", "2026-04", "2026-05"])

    def test_outbox_events_are_held_and_consistent(self):
        total = 0
        for report in self.reports:
            events = SEED.outbox_events(report)
            self.assertEqual(events[0]["event_type"], "ReportCreated")
            self.assertEqual(events[0]["payload"]["aggregateVersion"], 0)
            self.assertEqual(events[0]["payload"]["report"]["status"], "PUBLISHED")
            self.assertEqual(events[0]["payload"]["report"]["id"], report["id"])
            if report["status"] == "PUBLISHED":
                self.assertEqual(len(events), 1)
            else:
                self.assertEqual(len(events), 2)
                self.assertEqual(events[1]["event_type"], "ReportClosed")
                self.assertEqual(events[1]["payload"]["aggregateVersion"], 1)
                self.assertEqual(events[1]["payload"]["reason"], report["closure_reason"])
            total += len(events)
        self.assertEqual(total, 140)

    def test_manifest_is_json_serializable_and_complete(self):
        value = SEED.manifest(self.reports, ANCHOR, "qa-demo-v1")
        encoded = json.dumps(value, ensure_ascii=False)
        self.assertIn("qa-demo-v1", encoded)
        self.assertEqual(len(value["reports"]), 100)
        self.assertEqual(value["summary"]["outbox_events"], 140)
        self.assertEqual(len(value["reports"][0]["outboxEventIds"]), 1)


class SeedSqlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reports = SEED.build_reports(ANCHOR, "qa-demo-v1")
        cls.sql = SEED.build_seed_sql(cls.reports, "qa-demo-v1")
        cls.cleanup = SEED.build_cleanup_sql()

    def test_seed_sql_owns_rows_and_holds_events(self):
        self.assertIn(SEED.MARKER_FIELD, self.sql)
        self.assertIn(str(SEED.MARKER_ACTOR), self.sql)
        self.assertIn("'infinity'::timestamptz", self.sql)
        self.assertIn("published_at, attempts", self.sql)
        self.assertIn("NULL", self.sql)
        self.assertIn("ON CONFLICT (id) DO UPDATE", self.sql)
        self.assertIn("report_field_provenance", self.sql)
        self.assertIn("report_status_history", self.sql)
        self.assertIn("outbox_event", self.sql)
        self.assertIn("COMMIT;", self.sql)
        for report in self.reports:
            self.assertIn(report["id"], self.sql)

    def test_seed_sql_has_no_global_deletes(self):
        self.assertNotRegex(self.sql.upper(), r"DELETE\s+FROM\s+REPORTS\s*;")
        self.assertNotRegex(self.cleanup.upper(), r"DELETE\s+FROM\s+REPORTS\s*;")

    def test_cleanup_targets_only_marker_rows(self):
        self.assertIn(SEED.MARKER_FIELD, self.cleanup)
        self.assertIn(str(SEED.MARKER_ACTOR), self.cleanup)
        self.assertIn("FROM report_field_provenance", self.cleanup)
        self.assertIn("DELETE FROM reports WHERE id IN", self.cleanup)
        self.assertIn("CREATE TEMP TABLE qa_demo_seed_report", self.cleanup)

    def test_photo_keys_match_the_storage_broker(self):
        # The broker serves only report-images/<uuid>; cleanup deletes these exact keys, never a prefix.
        import re
        broker_key = re.compile(r"report-images/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
        keys = [image["object_key"] for report in self.reports for image in report["images"]]
        self.assertEqual(len(keys), 50)
        self.assertTrue(all(broker_key.fullmatch(key) for key in keys))
        deleted = []
        args = argparse.Namespace(photos="s3", s3_bucket="huellamap-photos-qa")
        storage = SEED.Storage.__new__(SEED.Storage)
        storage.args = args
        storage.client = type("Client", (), {"delete_object": lambda self, Bucket, Key: deleted.append(Key)})()
        storage.delete_keys(keys)
        self.assertEqual(deleted, keys)

    def test_generated_png_is_valid(self):
        image = next(image for report in self.reports for image in report["images"])
        data = image["bytes"]
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(data[-12:], b"\x00\x00\x00\x00IEND\xaeB`\x82")
        width = int.from_bytes(data[16:20], "big")
        height = int.from_bytes(data[20:24], "big")
        self.assertGreater(width, 0)
        self.assertGreater(height, 0)
        self.assertEqual(zlib.crc32(data[12:29]) & 0xFFFFFFFF, int.from_bytes(data[29:33], "big"))


class SeedGuardTests(unittest.TestCase):
    def test_local_requires_loopback_s3_endpoint(self):
        with self.assertRaises(SystemExit):
            SEED.guard(guard_namespace(s3_endpoint=""))

    def test_local_rejects_non_loopback_s3_endpoint(self):
        with self.assertRaises(SystemExit):
            SEED.guard(guard_namespace(s3_endpoint="https://s3.amazonaws.com"))

    def test_local_rejects_non_loopback_database_without_container(self):
        with self.assertRaises(SystemExit):
            SEED.guard(guard_namespace(db_host="db.example.com"))

    def test_production_looking_target_is_refused(self):
        with self.assertRaises(SystemExit):
            SEED.guard(guard_namespace(db_name="reports-prod"))

    def test_qa_requires_confirm_and_environment_marker(self):
        with self.assertRaises(SystemExit):
            SEED.guard(guard_namespace(environment="qa", s3_bucket="huellamap-qa"))
        with self.assertRaises(SystemExit):
            SEED.guard(guard_namespace(environment="qa", s3_bucket="huellamap-qa", confirm_qa=True))
        with self.assertRaises(SystemExit):
            SEED.guard(guard_namespace(environment="qa", s3_bucket="huellamap-reports-local", confirm_qa=True))

    def test_dry_run_skips_guards(self):
        SEED.guard(guard_namespace(execute=False, db_name="reports-prod", s3_endpoint=""))


if __name__ == "__main__":
    unittest.main()
