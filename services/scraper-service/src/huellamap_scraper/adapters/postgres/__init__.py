"""PostgreSQL: connection and migrations."""
import hashlib
import re
from importlib import resources

import psycopg

MIGRATION_LOCK = 5_900_001


def connect(dsn: str) -> psycopg.Connection:
    return psycopg.connect(dsn, autocommit=True, connect_timeout=10, application_name="huellamap-scraper")


def _migrations() -> list[tuple[int, str]]:
    folder = resources.files(__name__) / "migrations"
    found = [(int(match[1]), file.read_text(encoding="utf-8").replace("\r\n", "\n")) for file in folder.iterdir()
             if (match := re.fullmatch(r"V(\d+)__\w+\.sql", file.name))]
    return sorted(found)


def migrate(connection: psycopg.Connection) -> list[int]:
    """Applies what is missing, all or nothing. Refuses a migration that changed after it was applied."""
    applied = []
    with connection.transaction():
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
        connection.execute("CREATE TABLE IF NOT EXISTS schema_history (version integer PRIMARY KEY, checksum text NOT NULL, "
                           "applied_at timestamptz NOT NULL DEFAULT now())")
        known = dict(connection.execute("SELECT version, checksum FROM schema_history").fetchall())
        for version, sql in _migrations():
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            if version not in known:
                connection.execute(sql)
                connection.execute("INSERT INTO schema_history (version, checksum) VALUES (%s, %s)", (version, checksum))
                applied.append(version)
            elif known[version] != checksum:
                raise RuntimeError(f"migration V{version} changed after it was applied")
    return applied
