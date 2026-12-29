"""PostgreSQL adapters of the ports of the use case, and the outbox."""
import hashlib
from contextlib import contextmanager
from datetime import datetime
from uuid import UUID

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ...application.events import post_collected
from ...domain import identity
from ...domain.models import Image, Post, Share, SourceType, StoredImage

RUN_LOCK = 5_900_002


def _photo_key(image: Image) -> str:
    """The file name comes from the platform and points to the photo of a person, so only its hash is kept."""
    return hashlib.sha256(image.key.encode()).hexdigest()


@contextmanager
def single_run(connection: Connection):
    """Two runs at once would read the same groups twice. The lock disappears with the connection."""
    if not connection.execute("SELECT pg_try_advisory_lock(%s)", (RUN_LOCK,)).fetchone()[0]:
        raise RuntimeError("another run is active")
    try:
        yield
    finally:
        connection.execute("SELECT pg_advisory_unlock(%s)", (RUN_LOCK,))


class PostgresPosts:
    def __init__(self, connection: Connection):
        self.db = connection

    def add_new(self, posts: list[Post]) -> int:
        added = 0
        with self.db.transaction():
            for post in posts:
                post_id = identity.post_uuid(post)
                new = self.db.execute(
                    "INSERT INTO post (post_id, platform, source_id, source_post_id, source_type, source_name, is_monitored_source, "
                    "post_url, description, sensitive_info_types, sanitizer_version, published_at, collected_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    (post_id, post.platform, post.source_id, post.post_id, str(post.source_type), post.source_name,
                     post.is_monitored_source, post.post_url, post.description, post.sensitive_info_types, identity.VERSION,
                     post.published_at, post.collected_at)).rowcount
                added += new
                if new:
                    for position, image in enumerate(post.images):
                        self.db.execute("INSERT INTO post_image (post_id, position, photo_key, source_url) VALUES (%s,%s,%s,%s)",
                                        (post_id, position, _photo_key(image), image.url))
                for share in post.shared_in:
                    self.db.execute("INSERT INTO post_share VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                                    (post_id, share.source_id, share.post_id, share.source_name, share.post_url, share.published_at))
        return added

    def with_pending_images(self, since: datetime) -> list[Post]:
        return self._read("p.collected_at >= %s AND EXISTS (SELECT 1 FROM post_image i WHERE i.post_id = p.post_id "
                          "AND i.state = 'PENDING')", (since,))

    def update(self, posts: list[Post]) -> None:
        """Only the images change after a post is stored."""
        with self.db.transaction():
            for post in posts:
                for position, image in enumerate(post.images):
                    if image.storage_key:
                        values = ("STORED", image.storage_key, image.sha256, image.size_bytes)
                    elif image.rejected:
                        values = ("REJECTED", None, None, None)
                    else:
                        continue
                    self.db.execute("UPDATE post_image SET state = %s, object_key = %s, sha256 = %s, size_bytes = %s, source_url = NULL "
                                    "WHERE post_id = %s AND position = %s AND state = 'PENDING'",
                                    (*values, identity.post_uuid(post), position))

    def find_photo(self, key: str) -> StoredImage | None:
        row = self.db.execute("SELECT object_key, sha256, size_bytes FROM post_image WHERE photo_key = %s AND state = 'STORED' LIMIT 1",
                              (hashlib.sha256(key.encode()).hexdigest(),)).fetchone()
        return StoredImage(*row) if row else None

    def queue_ready(self, run_id: UUID, now: datetime, images_since: datetime) -> int:
        """A post is ready when none of its images can still arrive. Its state and its event change in one transaction."""
        queued = 0
        with self.db.transaction():
            self.db.execute("UPDATE post_image i SET state = 'EXPIRED', source_url = NULL FROM post p "
                            "WHERE p.post_id = i.post_id AND i.state = 'PENDING' AND p.collected_at < %s", (images_since,))
            for post in self._read("p.event_state = 'PENDING' AND NOT EXISTS (SELECT 1 FROM post_image i WHERE i.post_id = p.post_id "
                                   "AND i.state = 'PENDING')", (), "FOR UPDATE OF p SKIP LOCKED"):
                event = post_collected(post, run_id, now)
                if event:
                    self.db.execute("INSERT INTO outbox (event_id, aggregate_id, event_type, body) VALUES (%s,%s,%s,%s)",
                                    (event["eventId"], event["aggregateId"], event["eventType"], Jsonb(event)))
                    queued += 1
                self.db.execute("UPDATE post SET event_state = %s WHERE post_id = %s",
                                ("QUEUED" if event else "EMPTY", identity.post_uuid(post)))
        return queued

    def _read(self, condition: str, parameters: tuple, lock: str = "") -> list[Post]:
        with self.db.cursor(row_factory=dict_row) as cursor:
            rows = cursor.execute(f"SELECT p.* FROM post p WHERE {condition} ORDER BY p.collected_at, p.post_id {lock}",
                                  parameters).fetchall()
            ids = [row["post_id"] for row in rows]
            images, shares = {}, {}
            for row in cursor.execute("SELECT * FROM post_image WHERE post_id = ANY(%s) ORDER BY post_id, position", (ids,)):
                images.setdefault(row["post_id"], []).append(Image(
                    row["source_url"] or "", row["object_key"], row["sha256"], row["size_bytes"],
                    rejected=row["state"] in ("REJECTED", "EXPIRED")))
            for row in cursor.execute("SELECT * FROM post_share WHERE post_id = ANY(%s) ORDER BY post_id, published_at", (ids,)):
                shares.setdefault(row["post_id"], []).append(Share(
                    row["source_id"], row["source_name"], row["source_post_id"], row["post_url"], row["published_at"]))
        return [Post(
            post_id=row["source_post_id"], source_id=row["source_id"], source_name=row["source_name"],
            source_type=SourceType(row["source_type"]), is_monitored_source=row["is_monitored_source"], post_url=row["post_url"],
            description=row["description"], published_at=row["published_at"], collected_at=row["collected_at"],
            sensitive_info_types=row["sensitive_info_types"], shared_in=shares.get(row["post_id"], []),
            images=images.get(row["post_id"], []), platform=row["platform"]) for row in rows]


class PostgresCheckpoints:
    def __init__(self, connection: Connection):
        self.db = connection

    def group_ids(self) -> set[str]:
        return {row[0] for row in self.db.execute("SELECT group_id FROM checkpoint")}

    def last_published_at(self, group_id: str, start_at: datetime) -> datetime | None:
        row = self.db.execute("SELECT last_published_at FROM checkpoint WHERE group_id = %s AND start_at = %s",
                              (group_id, start_at)).fetchone()
        return row[0] if row else None

    def save(self, group_id: str, start_at: datetime, last_published_at: datetime) -> None:
        self.db.execute("INSERT INTO checkpoint (group_id, start_at, last_published_at) VALUES (%s,%s,%s) ON CONFLICT (group_id) "
                        "DO UPDATE SET start_at = EXCLUDED.start_at, last_published_at = EXCLUDED.last_published_at, updated_at = now()",
                        (group_id, start_at, last_published_at))


class PostgresOutbox:
    def __init__(self, connection: Connection):
        self.db = connection

    def deliver_next(self, send, retry_delay) -> bool | None:
        with self.db.transaction():
            row = self.db.execute("SELECT event_id, body, attempts FROM outbox WHERE published_at IS NULL AND next_attempt_at <= now() "
                                  "ORDER BY created_at, event_id LIMIT 1 FOR UPDATE SKIP LOCKED").fetchone()
            if row is None:
                return None
            event_id, body, attempts = row
            try:
                send(body)
            except Exception as error:  # any failure of the broker postpones the event
                self.db.execute("UPDATE outbox SET attempts = attempts + 1, next_attempt_at = now() + %s, last_error = %s "
                                "WHERE event_id = %s", (retry_delay(attempts), type(error).__name__, event_id))
                return False
            self.db.execute("UPDATE outbox SET attempts = attempts + 1, published_at = now(), last_error = NULL WHERE event_id = %s",
                            (event_id,))
            return True


def status(connection: Connection) -> dict:
    """Only counts and times: no content of any post."""
    with connection.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(
            "SELECT (SELECT count(*) FROM post) AS posts, "
            "(SELECT count(*) FROM post_image WHERE state = 'PENDING') AS \"pendingImages\", "
            "(SELECT count(*) FROM outbox WHERE published_at IS NULL) AS \"pendingEvents\", "
            "(SELECT min(created_at) FROM outbox WHERE published_at IS NULL) AS \"oldestPendingEvent\", "
            "(SELECT count(*) FROM checkpoint) AS sources, "
            "(SELECT min(updated_at) FROM checkpoint) AS \"oldestCheckpoint\"").fetchone()
