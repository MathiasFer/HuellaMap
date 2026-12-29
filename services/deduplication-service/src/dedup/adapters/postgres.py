"""PostgreSQL with pgvector. It works with a local server and with Supabase, direct or through its transaction pooler: no prepared
statements, no session locks and no search_path."""
import hashlib
import re
from contextlib import contextmanager
from datetime import datetime
from importlib import resources
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..domain import ImageHash, Item, Kind, SourceReference
from ..matching import Rules
from ..ports import TransientFailure

MIGRATION_LOCK, INDEX_LOCK = 7_200_001, 7_200_002
GENERIC_IMAGE = 3  # separate cases with the same image: it is a template, not the animal


@contextmanager
def connect(dsn: str):
    try:
        connection = psycopg.connect(dsn, autocommit=True, connect_timeout=10, prepare_threshold=None, application_name="huellamap-dedup")
    except psycopg.OperationalError:
        raise TransientFailure("database_unavailable") from None
    try:
        yield connection
    except (psycopg.OperationalError, psycopg.InterfaceError) as error:
        raise TransientFailure(f"database_{type(error).__name__}") from None
    finally:
        connection.close()


def migrate(db: psycopg.Connection) -> list[int]:
    applied = []
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
        db.execute("CREATE SCHEMA IF NOT EXISTS dedup")
        db.execute("CREATE TABLE IF NOT EXISTS dedup.schema_history (version integer PRIMARY KEY, checksum text NOT NULL, "
                   "applied_at timestamptz NOT NULL DEFAULT now())")
        known = dict(db.execute("SELECT version, checksum FROM dedup.schema_history").fetchall())
        files = sorted((int(match[1]), file) for file in (resources.files(__package__) / "migrations").iterdir()
                       if (match := re.fullmatch(r"V(\d+)__\w+\.sql", file.name)))
        for version, file in files:
            sql = file.read_text(encoding="utf-8").replace("\r\n", "\n")
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            if version not in known:
                db.execute(sql)
                db.execute("INSERT INTO dedup.schema_history (version, checksum) VALUES (%s, %s)", (version, checksum))
                applied.append(version)
            elif known[version] != checksum:
                raise RuntimeError(f"migration V{version} changed after it was applied")
    return applied


def _vector(values) -> str:
    return "[" + ",".join(format(value, ".7g") for value in values) + "]"


def _bits(value: int | None) -> str | None:
    return None if value is None else format(value, "064b")


class Index:
    def __init__(self, db: psycopg.Connection, model: str, dimensions: int):
        self.db, self.model, self.dimensions = db, model, dimensions

    @contextmanager
    def exclusive(self):
        """Search and store as one step. Without it, two equal posts at once would not see each other and both would be new."""
        with self.db.transaction():
            self.db.execute("SELECT pg_advisory_xact_lock(%s)", (INDEX_LOCK,))
            active = self.db.execute("SELECT name FROM dedup.embedding_model WHERE active").fetchone()
            if active is None or active[0] != self.model:
                raise TransientFailure("another_embedding_model_is_active")
            yield

    def register_model(self) -> None:
        """The first model starts active. Another one waits until `activate_model`."""
        with self.db.transaction():
            self.db.execute("SELECT pg_advisory_xact_lock(%s)", (INDEX_LOCK,))
            self.db.execute("INSERT INTO dedup.embedding_model (name, dimensions, active) SELECT %s, %s, NOT EXISTS "
                            "(SELECT 1 FROM dedup.embedding_model WHERE active) ON CONFLICT DO NOTHING", (self.model, self.dimensions))
            if self.db.execute("SELECT dimensions FROM dedup.embedding_model WHERE name = %s", (self.model,)).fetchone()[0] != self.dimensions:
                raise RuntimeError("the model is registered with other dimensions")

    def missing_embeddings(self, limit: int) -> list[tuple[Kind, UUID, str]]:
        rows = self.db.execute("SELECT kind, ref_id, text FROM dedup.item i WHERE text <> '' AND NOT EXISTS (SELECT 1 FROM dedup.item_embedding e "
                               "WHERE (e.kind, e.ref_id, e.model) = (i.kind, i.ref_id, %s)) ORDER BY kind, ref_id LIMIT %s", (self.model, limit))
        return [(Kind(kind), ref_id, text) for kind, ref_id, text in rows]

    def fill_embedding(self, kind: Kind, ref_id: UUID, text: str, embedding: list[float]) -> None:
        """Only if the text is still the same."""
        self.db.execute("INSERT INTO dedup.item_embedding SELECT kind, ref_id, %s, %s::extensions.vector FROM dedup.item "
                        "WHERE kind = %s AND ref_id = %s AND text = %s ON CONFLICT DO NOTHING",
                        (self.model, _vector(embedding), kind, ref_id, text))

    def activate_model(self) -> bool:
        """False while an item has no vector of this model. The change is one step for every worker."""
        with self.db.transaction():
            self.db.execute("SELECT pg_advisory_xact_lock(%s)", (INDEX_LOCK,))
            if self.missing_embeddings(1):
                return False
            self.db.execute("UPDATE dedup.embedding_model SET active = false WHERE active AND name <> %s", (self.model,))
            self.db.execute("UPDATE dedup.embedding_model SET active = true WHERE name = %s", (self.model,))
        return True

    def version(self, item: Item) -> int | None:
        row = self.db.execute("SELECT version FROM dedup.item WHERE kind = %s AND ref_id = %s", (item.kind, item.ref_id)).fetchone()
        return row[0] if row else None

    def put(self, item: Item, embedding: list[float] | None, version: int = 0) -> None:
        canonical = item.canonical or (None, None)
        self.db.execute(
            "INSERT INTO dedup.item (kind, ref_id, version, type, species, sex, size, colors, happened_at, place, latitude, longitude, text, "
            "text_hash, active, canonical_kind, canonical_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT (kind, ref_id) DO UPDATE SET version = EXCLUDED.version, type = EXCLUDED.type, species = EXCLUDED.species, "
            "sex = EXCLUDED.sex, size = EXCLUDED.size, colors = EXCLUDED.colors, happened_at = EXCLUDED.happened_at, place = EXCLUDED.place, "
            "latitude = EXCLUDED.latitude, longitude = EXCLUDED.longitude, text = EXCLUDED.text, text_hash = EXCLUDED.text_hash, "
            "active = EXCLUDED.active, updated_at = now()",
            (item.kind, item.ref_id, version, item.type, item.species, item.sex, item.size, sorted(item.colors), item.happened_at, item.place,
             item.latitude, item.longitude, item.text, item.text_hash, item.active, *canonical))
        key = (item.kind, item.ref_id)
        self.db.execute("DELETE FROM dedup.item_embedding WHERE kind = %s AND ref_id = %s", key)
        self.db.execute("DELETE FROM dedup.item_image WHERE kind = %s AND ref_id = %s", key)
        if embedding is not None:
            self.db.execute("INSERT INTO dedup.item_embedding VALUES (%s,%s,%s,%s::extensions.vector)", (*key, self.model, _vector(embedding)))
        for image in item.images:
            self.db.execute("INSERT INTO dedup.item_image VALUES (%s,%s,%s,%s::bit(64),%s::bit(64)) ON CONFLICT DO NOTHING",
                            (*key, image.sha256, _bits(image.phash), _bits(image.dhash)))
        for source in item.sources:
            self.db.execute("INSERT INTO dedup.item_source VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                            (*key, source.url, source.platform, source.type, source.name, source.published_at))

    def close(self, item: Item, version: int, removed: bool) -> None:
        """A closed report can still be recognised, without its text or place. A removed one leaves only its version."""
        key = (item.kind, item.ref_id)
        self.db.execute("INSERT INTO dedup.item (kind, ref_id, version, type, species, happened_at, active) VALUES (%s,%s,%s,%s,%s,%s,false) "
                        "ON CONFLICT (kind, ref_id) DO UPDATE SET version = EXCLUDED.version, active = false, text = '', place = NULL, "
                        "latitude = NULL, longitude = NULL, updated_at = now()", (*key, version, item.type, item.species, item.happened_at))
        if removed:
            for table in ("item_embedding", "item_image"):
                self.db.execute(f"DELETE FROM dedup.{table} WHERE kind = %s AND ref_id = %s", key)
            self.db.execute("UPDATE dedup.item SET text_hash = NULL, colors = '{}', sex = NULL, size = NULL WHERE kind = %s AND ref_id = %s", key)

    def candidates(self, item: Item, embedding: list[float] | None, rules: Rules, only: Kind | None = None,
                   limit: int = 200) -> list[tuple[Item, float | None]]:
        """Similar meaning near in time and place, plus every item with the same text or a similar photo at any date."""
        near = [_bits(image.phash) for image in item.images if image.phash is not None]
        box = rules.far_km / 111.0
        rows = self.db.cursor(row_factory=dict_row).execute(
            """
            WITH near AS (
                SELECT i.kind, i.ref_id FROM dedup.item i LEFT JOIN dedup.item_embedding e ON (e.kind, e.ref_id, e.model) = (i.kind, i.ref_id, %(model)s)
                WHERE i.happened_at BETWEEN %(at)s::timestamptz - make_interval(days => %(days)s) AND %(at)s::timestamptz + make_interval(days => %(days)s)
                  AND (i.species IS NULL OR %(species)s::text IS NULL OR i.species = %(species)s)
                  AND (i.latitude IS NULL OR %(lat)s::float8 IS NULL OR (abs(i.latitude - %(lat)s) <= %(box)s
                       AND abs(i.longitude - %(lon)s) <= %(box)s / greatest(0.1, cos(radians(%(lat)s)))))
                  AND e.embedding IS NOT NULL AND %(vector)s::text IS NOT NULL
                  AND (%(only)s::text IS NULL OR i.kind = %(only)s) AND (i.kind, i.ref_id) <> (%(kind)s, %(ref)s)
                ORDER BY e.embedding OPERATOR(extensions.<=>) %(vector)s::extensions.vector LIMIT %(limit)s
            ), hard AS (
                SELECT kind, ref_id FROM dedup.item WHERE text_hash = %(hash)s
                UNION SELECT kind, ref_id FROM dedup.item_image m WHERE sha256 = ANY(%(shas)s)
                   OR EXISTS (SELECT 1 FROM unnest(%(looks)s::text[]) look WHERE bit_count(m.phash # look::bit(64)) <= %(bits)s)
            )
            SELECT i.*, 1 - (e.embedding OPERATOR(extensions.<=>) %(vector)s::extensions.vector) AS similarity
            FROM dedup.item i LEFT JOIN dedup.item_embedding e ON (e.kind, e.ref_id, e.model) = (i.kind, i.ref_id, %(model)s)
            WHERE (i.kind, i.ref_id) IN (SELECT * FROM near UNION SELECT * FROM hard)
              AND (i.kind, i.ref_id) <> (%(kind)s, %(ref)s) AND (%(only)s::text IS NULL OR i.kind = %(only)s)
            ORDER BY i.kind, i.ref_id
            """, {"model": self.model, "at": item.happened_at, "days": rules.related_days, "species": item.species, "lat": item.latitude,
                  "lon": item.longitude, "box": box, "vector": None if embedding is None else _vector(embedding), "only": only,
                  "kind": item.kind, "ref": item.ref_id, "limit": limit, "hash": item.text_hash, "bits": rules.near_image,
                  "shas": [image.sha256 for image in item.images], "looks": near}).fetchall()
        return [(self._item(row), row["similarity"]) for row in rows]

    def generic_images(self, item: Item) -> frozenset[str]:
        rows = self.db.execute("SELECT m.sha256 FROM dedup.item_image m JOIN dedup.item i USING (kind, ref_id) WHERE m.sha256 = ANY(%s) "
                               "GROUP BY m.sha256 HAVING count(DISTINCT coalesce(i.canonical_id, i.ref_id)) >= %s",
                               ([image.sha256 for image in item.images], GENERIC_IMAGE))
        return frozenset(row[0] for row in rows)

    def get(self, kind: Kind, ref_id: UUID) -> Item | None:
        row = self.db.cursor(row_factory=dict_row).execute("SELECT * FROM dedup.item WHERE kind = %s AND ref_id = %s", (kind, ref_id)).fetchone()
        return self._item(row) if row else None

    def embedding(self, item: Item) -> list[float] | None:
        row = self.db.execute("SELECT embedding::text FROM dedup.item_embedding WHERE kind = %s AND ref_id = %s AND model = %s",
                              (item.kind, item.ref_id, self.model)).fetchone()
        return [float(value) for value in row[0].strip("[]").split(",")] if row else None

    def _item(self, row: dict) -> Item:
        key = (row["kind"], row["ref_id"])
        images = self.db.execute("SELECT sha256, phash::text, dhash::text FROM dedup.item_image WHERE kind = %s AND ref_id = %s ORDER BY sha256", key)
        return Item(
            kind=Kind(row["kind"]), ref_id=row["ref_id"], type=row["type"], species=row["species"], sex=row["sex"], size=row["size"],
            colors=frozenset(row["colors"]), happened_at=row["happened_at"], place=row["place"], latitude=row["latitude"], longitude=row["longitude"],
            text=row["text"], text_hash=row["text_hash"], active=row["active"],
            canonical=(Kind(row["canonical_kind"]), row["canonical_id"]) if row["canonical_id"] else None,
            images=tuple(ImageHash(sha, int(phash, 2) if phash else None, int(dhash, 2) if dhash else None) for sha, phash, dhash in images))

    def sources(self, root: tuple[Kind, UUID]) -> list[SourceReference]:
        """Every place where this case was published."""
        rows = self.db.execute("SELECT DISTINCT ON (s.url) s.platform, s.type, s.url, s.name, s.published_at FROM dedup.item_source s "
                               "JOIN dedup.item i USING (kind, ref_id) WHERE (i.kind, i.ref_id) = (%s, %s) OR (i.canonical_kind, i.canonical_id) = (%s, %s) "
                               "ORDER BY s.url, s.published_at", (*root, *root)).fetchall()
        return sorted((SourceReference(*row) for row in rows), key=lambda source: (source.published_at, source.url))

    def last_event(self, post_id: UUID) -> dict | None:
        row = self.db.execute("SELECT event FROM dedup.assessment WHERE post_id = %s ORDER BY revision DESC LIMIT 1", (post_id,)).fetchone()
        return row[0] if row else None

    def add_assessment(self, event: dict) -> None:
        payload = event["payload"]
        self.db.execute("INSERT INTO dedup.assessment (post_id, revision, result, recommendation, event) VALUES (%s,%s,%s,%s,%s)",
                        (payload["postId"], payload["revision"], payload["result"], payload["recommendation"], Jsonb(event)))

    def publish_next(self, send) -> bool:
        with self.db.transaction():
            row = self.db.execute("SELECT post_id, revision, event FROM dedup.assessment WHERE published_at IS NULL ORDER BY created_at, post_id, "
                                  "revision LIMIT 1 FOR UPDATE SKIP LOCKED").fetchone()
            if row is None:
                return False
            send(row[2])
            self.db.execute("UPDATE dedup.assessment SET published_at = now() WHERE post_id = %s AND revision = %s", row[:2])
            return True

    def reject_event(self, topic: str, partition: int, position: int, reason: str) -> None:
        self.db.execute("INSERT INTO dedup.rejected_event (topic, partition, position, reason) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                        (topic, partition, position, reason[:200]))

    def page(self, recommendation: str | None, result: str | None, limit: int, offset: int) -> tuple[list[dict], int]:
        """The last revision of each post, newest first."""
        query = ("FROM (SELECT DISTINCT ON (post_id) * FROM dedup.assessment ORDER BY post_id, revision DESC) a "
                 "WHERE (%s::text IS NULL OR recommendation = %s) AND (%s::text IS NULL OR result = %s)")
        filters = (recommendation, recommendation, result, result)
        rows = self.db.execute(f"SELECT event->'payload' {query} ORDER BY created_at DESC, post_id LIMIT %s OFFSET %s", (*filters, limit, offset))
        return [row[0] for row in rows], self.db.execute(f"SELECT count(*) {query}", filters).fetchone()[0]

    def forget(self, before: datetime) -> int:
        """Old closed reports. The external posts stay, because they stop the same post from coming back."""
        return self.db.execute("DELETE FROM dedup.item WHERE kind = 'NATIVE' AND NOT active AND updated_at < %s", (before,)).rowcount
