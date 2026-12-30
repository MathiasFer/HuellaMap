#!/usr/bin/env python3
"""Backup and restore of the database of Deduplication, which is in Supabase and not in AWS (HM-68).

  supabase-backup.py backup  <new folder>   an encrypted dump of the schema `dedup`, with the rows and the content hash of each table
  supabase-backup.py verify  <folder>       decrypt it and check its files; needs no database
  supabase-backup.py restore <folder>       into a database without the schema `dedup`, and compare each table with the backup

DEDUP_BACKUP_URL is the address of the database, and DEDUP_BACKUP_CA the file with the CA of Supabase. Use the address of the session
pooler (port 5432) or the direct one: pg_dump does not work with the transaction pooler (port 6543). The address and the passphrase are never
arguments, and they are not printed. A backup is refused if the data changes meanwhile, so stop Deduplication first.
"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import sys
import urllib.parse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import clean_account  # noqa: E402

# pg_dump must not be older than the server. Supabase has versions 15 and 17.
CLIENT = os.environ.get("DEDUP_BACKUP_CLIENT", "postgres:17-alpine")
DUMP, INVENTORY = "db/dedup.dump", "inventory.json"


class Database:
    def __init__(self, network):
        self.url = os.environ.get("DEDUP_BACKUP_URL", "")
        address = urllib.parse.urlsplit(self.url)
        if address.scheme not in ("postgres", "postgresql") or not address.hostname or not address.path.strip("/"):
            raise SystemExit("DEDUP_BACKUP_URL must be a PostgreSQL address with a host and a database")
        if address.port == 6543:
            raise SystemExit("This is the transaction pooler. Use the session pooler (port 5432) or the direct address")
        if address.query:
            raise SystemExit("DEDUP_BACKUP_URL must not have options: this program sets those of TLS")
        self.options = ["--network", network] if network else []
        self.environment = {"DATABASE": self.url, "PGCONNECT_TIMEOUT": "15"}
        # A name without a dot is a container of a local test.
        if "." in address.hostname:
            ca = Path(os.environ.get("DEDUP_BACKUP_CA", "")).resolve()
            if not ca.is_file():
                raise SystemExit("DEDUP_BACKUP_CA must be the file with the CA of Supabase")
            self.options += ["--mount", f"type=bind,src={ca},dst=/ca.pem,readonly"]
            self.environment |= {"PGSSLMODE": "verify-full", "PGSSLROOTCERT": "/ca.pem"}

    def run(self, command, data=None):
        names = [item for name in self.environment for item in ("-e", name)]
        return clean_account.execute(["docker", "run", "--rm", "-i", *self.options, *names, CLIENT, "sh", "-ec", command], data=data,
                                     env={**self.environment, "MSYS_NO_PATHCONV": "1"}).stdout

    def query(self, sql):
        return self.run('psql "$DATABASE" -XqAt -v ON_ERROR_STOP=1 -f -', sql.encode()).decode()

    def exists(self):
        return self.query("SELECT count(*) FROM pg_namespace WHERE nspname = 'dedup'").strip() == "1"

    def inventory(self):
        """Rows and content hash of each table, and its protection. The order must not depend on the language of the server."""
        tables = [line.split("|") for line in self.query(
            "SELECT relname, relrowsecurity FROM pg_class WHERE relnamespace = 'dedup'::regnamespace AND relkind = 'r' ORDER BY 1").splitlines()]
        if not tables or any(not name.replace("_", "").isalnum() for name, _ in tables):
            raise SystemExit("The schema dedup has no tables, or they have unexpected names")
        # One session, so every table is from the same moment. A row starts with a parenthesis, so it is never a title.
        output = self.query("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\n" + "".join(
            f'\\echo @{name}\nCOPY (SELECT t::text FROM dedup."{name}" t ORDER BY t::text COLLATE "C") TO STDOUT;\n' for name, _ in tables) + "COMMIT;\n")
        rows, current = {}, None
        for line in output.split("\n")[:-1]:
            if line.startswith("@"):
                current = rows.setdefault(line[1:], [])
            else:
                current.append(line)
        found = {name: {"rows": len(rows[name]), "sha256": hashlib.sha256("\n".join(rows[name]).encode()).hexdigest(), "row_security": security == "t"}
                 for name, security in tables}
        return found


def backup(folder, database):
    if folder.exists() and any(folder.iterdir()):
        raise SystemExit("The folder of a new backup must be empty")
    if not database.exists():
        raise SystemExit("The database has no schema dedup")
    vault, before = clean_account.Vault(folder), database.inventory()
    dump = database.run('pg_dump "$DATABASE" --format=custom --schema=dedup --no-owner')
    if database.inventory() != before:
        raise SystemExit("The data changed during the backup. Stop Deduplication and try again")
    vault.write(DUMP, dump)
    vault.write(INVENTORY, json.dumps(before).encode())
    vault.seal({"created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), "schema": "dedup"})
    return before


def verify(folder):
    manifest = folder / "backup.json"
    if not manifest.is_file():
        raise SystemExit("The backup has no backup.json, so it was not completed")
    files = json.loads(manifest.read_text(encoding="utf-8"))["files"]
    if set(files) != {f"{DUMP}.gpg", f"{INVENTORY}.gpg"} or any(
            not (folder / name).is_file() or hashlib.sha256((folder / name).read_bytes()).hexdigest() != digest for name, digest in files.items()):
        raise SystemExit("A file of the backup is missing or damaged")
    vault = clean_account.Vault(folder)
    dump, inventory = vault.read(DUMP), json.loads(vault.read(INVENTORY))
    if not dump.startswith(b"PGDMP"):
        raise SystemExit("The backup has no database dump")
    return dump, inventory


def restore(folder, database):
    dump, expected = verify(folder)
    if database.exists():
        raise SystemExit("The database already has the schema dedup. This program never replaces it")
    database.query("CREATE SCHEMA IF NOT EXISTS extensions; CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA extensions;")
    # All or nothing. The version 17 writes one setting that older servers do not know, so its text goes through psql.
    database.run("""cat > /tmp/dump; pg_restore --no-owner -f /tmp/all.sql /tmp/dump; sed -i '/^SET transaction_timeout = 0;$/d' /tmp/all.sql
        psql "$DATABASE" -Xq -v ON_ERROR_STOP=1 --single-transaction -f /tmp/all.sql >/dev/null""", dump)
    if database.inventory() != expected:
        raise SystemExit("The restored data is different from the backup. Do not use this database")
    # The roles of the HTTP API of Supabase must not read the schema.
    if database.query("SELECT count(*) FROM pg_roles WHERE rolname IN ('anon', 'authenticated') AND "
                      "has_schema_privilege(oid, 'dedup', 'USAGE')").strip() != "0":
        raise SystemExit("The HTTP API of Supabase can read the restored schema. Do not use this database")
    return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("backup", "verify", "restore"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--network", help="Docker network of a local test")
    options = parser.parse_args()
    folder = options.folder.resolve()
    if options.action == "verify":
        tables = verify(folder)[1]
    else:
        tables = {"backup": backup, "restore": restore}[options.action](folder, Database(options.network))
    for name, table in sorted(tables.items()):
        print(f"{name}: {table['rows']} rows")
    print(f"{options.action}: complete")


if __name__ == "__main__":
    main()
