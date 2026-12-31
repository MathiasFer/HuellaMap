"""scripts/park-seed-events.py: its guards with a simulated account, and its SQL with the real migrations and the real query of Reports."""
import importlib.util
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
SPEC = importlib.util.spec_from_file_location("park_seed_events", ROOT / "scripts/park-seed-events.py")
tool = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tool)
REPORTS = ROOT / "services/reports-service/src/main"
IMAGE = re.search(r'"(docker\.io/postgis/postgis@sha256:[a-f0-9]{64})"', (tool.clean_account.STACK / "database.tf").read_text(encoding="utf-8"))[1]
CLAIM = re.search(r'claimOutboxRecord\(\) \{\s+return jdbc\.query\("""(.*?)RETURNING',
                  (REPORTS / "java/org/huellamap/reports/infrastructure/ReportRepository.java").read_text(encoding="utf-8"), re.S)[1]
HELD = "qa-demo-seed qa-demo-v1 held; release explicitly"
DATA = f"""
INSERT INTO reports (publisher_id, type, species, sex, size, age_range, colors, description, location, location_accuracy_meters, valid_until)
  SELECT gen_random_uuid(), 'LOST', 'DOG', 'MALE', 'M', 'A', '{{black}}', 'x', 'POINT(-78 0)', 1, now() + interval '9 days' FROM generate_series(1, 105);
INSERT INTO outbox_event (aggregate_id, event_type, payload, created_at, last_error, claimed_until)
  SELECT id, 'ReportCreated', '{{}}', now() - interval '3 days', '{HELD}', 'infinity' FROM (SELECT id FROM reports ORDER BY id LIMIT 100) r;
INSERT INTO outbox_event (aggregate_id, event_type, payload, created_at, last_error, claimed_until)
  SELECT id, 'ReportClosed', '{{}}', now() - interval '2 days', '{HELD}', 'infinity' FROM (SELECT id FROM reports ORDER BY id LIMIT 40) r;
INSERT INTO outbox_event (aggregate_id, event_type, payload) SELECT id, 'ReportSnapshot', '{{}}' FROM reports;
"""


class Account:
    def __init__(self, **state):
        self.state = {"lifecycle": "up", "stage": "running", "events": {}, **state}
        self.time = True

    def enough(self, _operation, _needed):
        return self.time

    def teardown_minutes(self):
        return 60

    def init(self):
        pass

    def outputs(self):
        return {"database_bootstrap": {"task_definition": "task"}}


class GuardTest(unittest.TestCase):
    def test_it_only_starts_with_qa_ready_the_outbox_off_and_time(self):
        started = []
        launcher = type("Launcher", (), {"run_task": staticmethod(lambda *args: started.append(args))})
        with patch.object(tool.clean_account, "script", lambda _name: launcher), patch("builtins.print"):
            for state in ({"lifecycle": "down"}, {"stage": "services"}, {"events": {"outbox": True}}, {"events": {"backfill": True}}):
                with self.subTest(state), self.assertRaises(SystemExit):
                    tool.park(Account(**state), "park")
            late = Account()
            late.time = False
            with self.assertRaises(SystemExit):
                tool.park(late, "undo")
            self.assertEqual(started, [])
            for action in ("check", "park", "undo", "verify"):
                tool.park(Account(events={"outbox": action == "verify"}), action)
                _, task, containers, _, (override,) = started[-1]
                self.assertEqual((task, containers, override["name"]), ("task", ("fetch", "bootstrap"), "bootstrap"))
                self.assertIn({"name": "ACTION", "value": action}, override["environment"])


class DatabaseTest(unittest.TestCase):
    def setUp(self):
        self.name = f"huellamap-park-{secrets.token_hex(4)}"
        self.addCleanup(subprocess.run, ["docker", "rm", "-f", "-v", self.name], capture_output=True)
        subprocess.run(["docker", "run", "-d", "--name", self.name, "--network", "none", "-e", "POSTGRES_PASSWORD=test-only", IMAGE],
                       check=True, capture_output=True)
        for _ in range(60):
            if subprocess.run(["docker", "exec", self.name, "pg_isready", "-q", "-h", "127.0.0.1"], capture_output=True).returncode == 0:
                break
            time.sleep(1)
        # The same kind of administrator as in RDS: not a superuser, and a member of the role that owns the data.
        self.sql("CREATE ROLE reports; CREATE ROLE admin LOGIN CREATEROLE; GRANT reports TO admin WITH INHERIT TRUE, SET TRUE;", "postgres")
        self.sql("CREATE DATABASE reports OWNER reports;", "postgres")
        self.sql("CREATE EXTENSION postgis;")
        migrations = sorted((REPORTS / "resources/db/migration").glob("V*.sql"), key=lambda path: int(re.match(r"V(\d+)", path.name)[1]))
        self.sql("SET ROLE reports;\n" + "\n".join(path.read_text(encoding="utf-8") for path in migrations) + DATA)

    def sql(self, text, database="reports"):
        result = subprocess.run(["docker", "exec", "-i", self.name, "psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", database],
                                input=text.encode(), capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode()[-600:])
        return result.stdout.decode().strip()

    def task(self, action):
        (override,) = tool.overrides(action)
        names = [item for row in override["environment"] for item in ("-e", f"{row['name']}={row['value']}")]
        return subprocess.run(["docker", "exec", "-e", "PGUSER=admin", *names, self.name, "bash", "-c", *override["command"]],
                              capture_output=True, text=True)

    def publish(self):
        """What the publisher of Reports does until nothing is left. It returns how many snapshots and seed events were published."""
        claim = CLAIM.replace("'", "''")
        self.sql(f"""DO $$ DECLARE k integer; BEGIN LOOP EXECUTE '{claim}'; GET DIAGNOSTICS k = ROW_COUNT; EXIT WHEN k = 0;
            UPDATE outbox_event SET published_at = now(), claimed_until = NULL WHERE attempts = 1 AND published_at IS NULL; END LOOP; END $$;""")
        return self.sql("SELECT count(*) FILTER (WHERE event_type = 'ReportSnapshot'), count(*) FILTER (WHERE last_error IS NOT NULL) "
                        "FROM outbox_event WHERE published_at IS NOT NULL;")

    def parked(self):
        return self.sql("SELECT count(*) FROM outbox_event WHERE parked_at IS NOT NULL;")

    def test_the_held_events_block_the_snapshots_until_they_are_parked(self):
        before = self.sql("SELECT md5(string_agg(r::text, '' ORDER BY id)) FROM reports r;")
        check = self.task("check")
        self.assertEqual((check.returncode, self.parked()), (0, "0"), check.stderr)
        self.assertEqual(self.publish(), "5|0", "only the reports without a held event")
        for _ in range(2):
            result = self.task("park")
            self.assertEqual((result.returncode, self.parked()), (0, "140"), result.stderr)
        self.assertEqual(self.publish(), "105|0", "every snapshot, and no event of the seed")
        self.assertEqual(self.sql("SELECT md5(string_agg(r::text, '' ORDER BY id)) FROM reports r;"), before)

    def test_the_recovery_gives_back_the_same_rows_with_evidence(self):
        rows = "SELECT md5(string_agg(o::text, '' ORDER BY id)) FROM outbox_event o;"
        original, evidence = self.sql(rows), []
        for action, parked in (("park", "140"), ("undo", "0"), ("undo", "0"), ("park", "140"), ("undo", "0")):
            result = self.task(action)
            self.assertEqual((result.returncode, self.parked()), (0, parked), result.stderr)
            evidence += re.findall(r"^EVIDENCE .*events=140 .*sha256=([0-9a-f]{64})", result.stdout, re.M)
        self.assertEqual((len(evidence), len(set(evidence))), (10, 1), "the same rows before and after every action")
        self.assertEqual(self.sql(rows), original)
        self.assertNotIn("Report", result.stdout, "no content of the events in the log")

    def test_the_verification_finds_a_report_that_did_not_arrive(self):
        for name, service in (("analytics", "analytics-service"), ("map", "map-service")):
            self.sql(f"CREATE ROLE {name} LOGIN; GRANT {name} TO admin WITH INHERIT TRUE, SET TRUE;", "postgres")
            self.sql(f"CREATE DATABASE {name} OWNER {name};", "postgres")
            self.sql("CREATE EXTENSION postgis;", name)
            files = sorted((ROOT / f"services/{service}/src/main/resources/db/migration").glob("V*.sql"))
            self.sql(f"SET ROLE {name};\n" + "\n".join(path.read_text(encoding="utf-8") for path in files), name)
        self.sql("REVOKE CONNECT ON DATABASE reports, analytics, map, postgres, template1 FROM PUBLIC; "
                 "GRANT CONNECT ON DATABASE reports, analytics, map TO admin;", "postgres")
        self.assertIn("snapshots=0 ", self.task("verify").stdout, "nothing was published")
        self.task("park"), self.publish()
        reports = self.sql("SELECT string_agg(format('(%L, true)', id), ',') FROM reports;")
        self.sql(f"INSERT INTO map_report (report_id, removed) VALUES {reports};", "map")
        self.sql(f"INSERT INTO report_fact (report_id, status, closure_reason, lifecycle_version, closed_at) SELECT id::uuid, 'CLOSED', 'REUNITED', 1, now() FROM (VALUES {reports}) r (id, x);", "analytics")
        good = self.task("verify")
        self.assertEqual(good.returncode, 0, good.stdout + good.stderr)
        self.assertIn("reports=105 snapshots=105 waiting=0 seed_released=0 analytics=105 map=105 quarantined=0+0", good.stdout)
        self.sql("GRANT CONNECT ON DATABASE reports TO map;", "postgres")
        crossed = self.task("verify")
        self.assertTrue(crossed.returncode and "map in reports" in crossed.stdout, crossed.stdout)
        self.sql("REVOKE CONNECT ON DATABASE reports FROM map;", "postgres")
        self.sql("DELETE FROM map_report WHERE report_id = (SELECT min(report_id::text)::uuid FROM map_report);", "map")
        self.assertNotEqual(self.task("verify").returncode, 0)

    def test_an_unexpected_set_changes_nothing(self):
        for change in ("DELETE FROM outbox_event WHERE id = (SELECT id FROM outbox_event WHERE last_error IS NOT NULL LIMIT 1);",
                       "INSERT INTO outbox_event (aggregate_id, event_type, payload, last_error, claimed_until, attempts) "
                       f"SELECT id, 'ReportCreated', '{{}}', '{HELD}', 'infinity', 1 FROM reports LIMIT 1;"):
            self.sql(change)
            result = self.task("park")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Nothing was changed", result.stderr)
            self.assertEqual(self.parked(), "0")


if __name__ == "__main__":
    unittest.main()
