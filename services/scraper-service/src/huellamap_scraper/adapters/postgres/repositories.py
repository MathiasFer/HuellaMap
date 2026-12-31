"""PostgreSQL adapters of the ports of the use case, and the outbox."""
import hashlib
from contextlib import contextmanager
from datetime import datetime
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ...application.events import post_collected
from ...application.ports import RunProgress
from ...domain import identity
from ...domain.coverage import Coverage
from ...domain.models import Image, Post, Share, SourceType, StoredImage

RUN_LOCK = 5_900_002


def _photo_key(image: Image) -> str:
    """The file name comes from the platform and points to the photo of a person, so only its hash is kept."""
    return hashlib.sha256(image.key.encode()).hexdigest()


class RunActive(RuntimeError):
    """Another process is collecting."""


@contextmanager
def single_run(connection: Connection):
    """Two runs at once would read the same groups twice. The lock disappears with the connection."""
    if not connection.execute("SELECT pg_try_advisory_lock(%s)", (RUN_LOCK,)).fetchone()[0]:
        raise RunActive("another run is active")
    try:
        yield
    finally:
        if not connection.closed:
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

    def get(self, group_id: str) -> Coverage | None:
        row = self.db.execute("SELECT covered_from, covered_until FROM checkpoint WHERE group_id = %s", (group_id,)).fetchone()
        return Coverage(*row) if row else None

    def by_source(self) -> dict[str, Coverage]:
        return {key: Coverage(since, until) for key, since, until in self.db.execute(
            "SELECT coalesce(source_key, group_id), covered_from, covered_until FROM checkpoint")}

    def save(self, group_id: str, source_key: str, coverage: Coverage) -> None:
        self.db.execute("INSERT INTO checkpoint (group_id, source_key, covered_from, covered_until) VALUES (%s,%s,%s,%s) "
                        "ON CONFLICT (group_id) DO UPDATE SET source_key = EXCLUDED.source_key, covered_from = EXCLUDED.covered_from, "
                        "covered_until = EXCLUDED.covered_until, updated_at = now()",
                        (group_id, source_key, coverage.covered_from, coverage.covered_until))


class PostgresRuns:
    """The collections that administrators asked for. At most one is waiting or running (collection_run_active)."""

    # A request that nobody took is not started later: after a restoration it would be a collection that nobody asked for now.
    REQUEST_LIFE = "10 minutes"

    def __init__(self, connection: Connection):
        self.db = connection

    def _expire(self) -> None:
        self.db.execute("UPDATE collection_run SET state = 'INTERRUPTED', reason = 'NOT_STARTED', finished_at = now() "
                        "WHERE state = 'REQUESTED' AND requested_at < now() - %s::interval", (self.REQUEST_LIFE,))

    def request(self, administrator: UUID) -> dict | None:
        """None if another collection is active."""
        self._expire()
        run_id = uuid4()
        added = self.db.execute("INSERT INTO collection_run (run_id, requested_by) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                                (run_id, administrator)).rowcount
        return next(run for run in self.recent(5) if run["runId"] == run_id) if added else None

    def claim(self) -> UUID | None:
        self._expire()
        row = self.db.execute("UPDATE collection_run SET state = 'RUNNING', started_at = now() WHERE state = 'REQUESTED' "
                              "RETURNING run_id").fetchone()
        return row[0] if row else None

    def interrupt_abandoned(self) -> None:
        """Only with the lock of single_run: then a run that still says RUNNING has no process."""
        self.db.execute("UPDATE collection_run SET state = 'INTERRUPTED', reason = 'INTERRUPTED', finished_at = now() WHERE state = 'RUNNING'")

    def last_finished(self) -> tuple[UUID, datetime, bool, RunProgress] | None:
        row = self.db.execute("SELECT run_id, finished_at, state = 'COMPLETED', sources_total, sources_done, posts_found, posts_stored, "
                              "failures FROM collection_run WHERE started_at IS NOT NULL AND finished_at IS NOT NULL "
                              "ORDER BY finished_at DESC LIMIT 1").fetchone()
        return (*row[:3], RunProgress(*row[3:])) if row else None

    def save_progress(self, run_id: UUID, progress: RunProgress) -> None:
        self.db.execute("UPDATE collection_run SET sources_total = %s, sources_done = %s, posts_found = %s, posts_stored = %s, "
                        "failures = %s WHERE run_id = %s AND state = 'RUNNING'",
                        (progress.sources_total, progress.sources_done, progress.posts_found, progress.posts_stored,
                         progress.failures, run_id))

    def finish(self, run_id: UUID, state: str, reason: str | None) -> None:
        self.db.execute("UPDATE collection_run SET state = %s, reason = %s, finished_at = now() WHERE run_id = %s AND state = 'RUNNING'",
                        (state, reason, run_id))

    def recent(self, limit: int) -> list[dict]:
        with self.db.cursor(row_factory=dict_row) as cursor:
            return cursor.execute(
                "SELECT run_id AS \"runId\", state, reason, requested_at AS \"requestedAt\", started_at AS \"startedAt\", "
                "finished_at AS \"finishedAt\", sources_total AS \"sourcesTotal\", sources_done AS \"sourcesDone\", "
                "posts_found AS \"postsFound\", posts_stored AS \"postsStored\", failures FROM collection_run "
                "ORDER BY requested_at DESC, run_id LIMIT %s", (limit,)).fetchall()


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

    def waiting(self) -> bool:
        return self.db.execute("SELECT EXISTS (SELECT FROM outbox WHERE published_at IS NULL AND next_attempt_at <= now())").fetchone()[0]


def status(connection: Connection) -> dict:
    """Only counts and times: no content of any post."""
    with connection.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(
            "SELECT (SELECT count(*) FROM post) AS posts, "
            "(SELECT count(*) FROM post_image WHERE state = 'PENDING') AS \"pendingImages\", "
            "(SELECT count(*) FROM outbox WHERE published_at IS NULL) AS \"pendingEvents\", "
            "(SELECT min(created_at) FROM outbox WHERE published_at IS NULL) AS \"oldestPendingEvent\"").fetchone()
