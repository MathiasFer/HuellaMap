#!/usr/bin/env python3
"""Repeatable, read-only source dump and verified QA RDS rehearsal restore."""

from pathlib import Path
import argparse
import re
import select
import subprocess
import tempfile
import urllib.request

import runpy
from types import SimpleNamespace

rds = SimpleNamespace(**runpy.run_path(str(Path(__file__).with_name("provision-rds-databases.py"))))


SOURCE = "huellamap-qa-postgres"
MAX_SOURCE_BYTES = 128 * 1024 * 1024
# PostgreSQL attributes of extension-owned binary objects may legitimately change with PostGIS.
INVENTORY = r"""
SELECT format('SELECT %L || chr(9) || count(*) FROM %I.%I', n.nspname || '.' || c.relname, n.nspname, c.relname)
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r','p')
AND NOT EXISTS (SELECT FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
ORDER BY 1 \gexec
SELECT 'constraints' || chr(9) || count(*) FROM pg_constraint c
WHERE c.connamespace = 'public'::regnamespace
AND NOT EXISTS (SELECT FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.conrelid AND d.deptype = 'e');
SELECT 'indexes' || chr(9) || count(*) FROM pg_indexes
WHERE schemaname = 'public' AND tablename <> 'spatial_ref_sys';
SELECT format('SELECT %L || chr(9) || last_value || chr(9) || is_called FROM %I.%I',
'sEQUENCE:' || schemaname || '.' || sequencename, schemaname, sequencename)
FROM pg_sequences WHERE schemaname = 'public' ORDER BY 1 \gexec
SELECT format('SELECT %L || chr(9) || md5(coalesce(string_agg(h, '''' ORDER BY h), '''')) FROM (SELECT md5(to_jsonb(x)::text) h FROM %s x) hashes',
              'fingerprint:' || name, to_regclass('public.' || name))
FROM unnest(ARRAY['reports','report_images','flyway_schema_history','outbox_event','failed_event']) AS t(name)
WHERE to_regclass('public.' || name) IS NOT NULL ORDER BY 1 \gexec
"""


def run(command, data=None):
    result = subprocess.run(command, input=data, capture_output=True, timeout=180, check=False)
    if result.returncode:
        diagnostic = result.stderr.decode("utf-8", errors="replace").lower()
        known = ("must be owner of extension", "permission denied", "already exists",
                 "duplicate key value", "invalid byte sequence", "unrecognized configuration parameter",
                 "syntax error", "does not exist", "could not execute query")
        category = next((reason for reason in known if reason in diagnostic), "unclassified")
        raise SystemExit(f"{command[0]} failed ({category}). SQL and row contents suppressed.")
    return result.stdout


def source_command(tool, db, *flags):
    return ["docker", "exec", "-i", SOURCE, "sh", "-ec",
            'tool=$1; db=$2; shift 2; exec "$tool" -U "$POSTGRES_USER" -d "$db" "$@"',
            "sh", tool, db, *flags]


def source_archive(db):
    with subprocess.Popen(source_command("psql", db, "-XqAt", "-v", "ON_ERROR_STOP=1"),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True) as session:
        try:
            session.stdin.write("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; SELECT pg_export_snapshot();\n")
            session.stdin.flush()
            if not select.select([session.stdout], [], [], 20)[0]:
                session.kill()
                raise SystemExit("PostgreSQL snapshot acquisition timed out")
            snapshot = session.stdout.readline().strip()
            if not re.fullmatch(r"[0-9A-Fa-f-]+", snapshot):
                raise SystemExit("Failed to acquire an exported PostgreSQL snapshot")
            begin = f"BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; SET TRANSACTION SNAPSHOT '{snapshot}';\n"
            size = run(source_command("psql", db, "-XqAt"),
                       b"SELECT pg_database_size(current_database());\n")
            if int(size) > MAX_SOURCE_BYTES:
                raise SystemExit("Source exceeds memory-only rehearsal cap")
            if db == "reports":
                custom = r"""
SELECT format('SELECT count(*) FROM %s %s', config[1]::regclass, clause[1])
FROM (SELECT extconfig config, extcondition clause FROM pg_extension WHERE extname='postgis') c
WHERE config[1] IS NOT NULL \gexec
"""
                output = run(source_command("psql", db, "-XqAt", "-v", "ON_ERROR_STOP=1"),
                             (begin + custom).encode()).strip()
                if output not in (b"", b"0"):
                    raise SystemExit("Custom PostGIS reference rows require a reviewed restore list")
            inventory = run(source_command("psql", db, "-XqAt", "-v", "ON_ERROR_STOP=1"),
                            (begin + INVENTORY).encode()).decode()
            archive = run(source_command("pg_dump", db, "-Fc", "--no-owner", "--no-acl",
                                         f"--snapshot={snapshot}"))
            if len(archive) > MAX_SOURCE_BYTES:
                raise SystemExit("Archive exceeds memory-only rehearsal cap")
            return archive, sorted(inventory.splitlines())
        finally:
            if session.poll() is None:
                try:
                    session.stdin.write("ROLLBACK;\n\\q\n")
                    session.stdin.flush()
                except BrokenPipeError:
                    pass


def restore(directory, info, destination, password, archive):
    host = info["Endpoint"]["Address"]
    pgpass = directory / "pgpass"
    pgpass.write_text(f"{host}:5432:{destination}:{destination}:{password}\n", encoding="ascii")
    pgpass.chmod(0o600)
    command = ["docker", "run", "--rm", "-i", "--network", "host",
               "--entrypoint", "pg_restore", "-v", f"{directory}:/run/hm36:ro",
               "-e", "PGPASSFILE=/run/hm36/pgpass", "-e", "PGSSLMODE=verify-full",
               "-e", "PGSSLROOTCERT=/run/hm36/rds.pem", rds.PSQL_IMAGE]
    toc = run(command + ["--list"], archive).decode()
    # RDS already owns the installed PostGIS extension and its stock reference catalog.
    omit = re.compile(r"\b(?:EXTENSION\s+(?:-\s+)?postgis|TABLE DATA public spatial_ref_sys)\b", re.IGNORECASE)
    (directory / "restore.list").write_text(
        "\n".join(line for line in toc.splitlines() if not omit.search(line)) + "\n",
        encoding="utf-8",
    )
    run(command + [
        "--no-owner", "--no-acl", "--exit-on-error", "--single-transaction",
        "--use-list=/run/hm36/restore.list",
        f"--dbname=host={host} port=5432 user={destination} dbname={destination} connect_timeout=5",
    ], archive)


def assert_source_frozen(database):
    query = f"""
SELECT CASE WHEN NOT rolcanlogin AND NOT EXISTS (
  SELECT FROM pg_stat_activity
  WHERE datname = current_database() AND backend_type = 'client backend'
  AND pid <> pg_backend_pid()
) THEN 'frozen' ELSE 'active' END FROM pg_roles WHERE rolname = '{database}';
"""
    state = run(source_command("psql", database, "-XqAt", "-v", "ON_ERROR_STOP=1"), query.encode())
    if state.strip() != b"frozen":
        raise SystemExit("The source application role must have NOLOGIN and all other clients must be disconnected.")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", choices=rds.SERVICES)
    parser.add_argument("--target", choices=("rehearsal", "cutover"), default="rehearsal")
    parser.add_argument("--confirm-write-freeze", action="store_true")
    args = parser.parse_args()
    if args.target == "cutover" and not (args.confirm_write_freeze and args.database):
        parser.error("Cutover requires a single --database and --confirm-write-freeze")
    if rds.aws("sts", "get-caller-identity")["Account"] != rds.ACCOUNT:
        raise SystemExit("Unexpected AWS account")
    info = rds.aws("rds", "describe-db-instances", "--db-instance-identifier", rds.INSTANCE)["DBInstances"][0]
    if info["PubliclyAccessible"] or not info["StorageEncrypted"] or info["DBInstanceStatus"] != "available":
        raise SystemExit("Expected private, encrypted, available RDS instance")
    with tempfile.TemporaryDirectory(prefix="hm36-rds-restore-") as temp:
        directory = Path(temp)
        with urllib.request.urlopen(rds.CA_URL, timeout=15) as response:
            (directory / "rds.pem").write_bytes(response.read(1_000_000))
        for db in (args.database,) if args.database else rds.SERVICES:
            if args.target == "cutover":
                assert_source_frozen(db)
            destination = db if args.target == "cutover" else f"{db}_rehearsal"
            access = rds.parameter(directory, f"{rds.PARAM_PREFIX}/{args.target}/{db}/DB_PASSWORD")
            host = info["Endpoint"]["Address"]
            before = rds.sql(directory, host, destination, access, destination, INVENTORY)
            if any(line not in ("constraints\t0", "indexes\t0") for line in before.splitlines()):
                raise SystemExit(f"Rehearsal database must be empty: {destination}")
            print(f"{destination}: capturing consistent source snapshot", flush=True)
            archive, source_rows = source_archive(db)
            print(f"{destination}: restoring through verified TLS", flush=True)
            if args.target == "cutover":
                assert_source_frozen(db)
            restore(directory, info, destination, access, archive)
            target = rds.sql(directory, host, destination, access, destination, INVENTORY)
            if sorted(target.splitlines()) != source_rows:
                raise SystemExit(f"Inventory mismatch: {destination}")
            print(f"{destination}: verified row counts, constraints, indexes and sequence state")
            del archive


if __name__ == "__main__":
    main()
