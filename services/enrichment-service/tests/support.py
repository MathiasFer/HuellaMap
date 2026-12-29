import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from enrichment.adapters.memory import MemoryPosts, MemoryQueue, MemoryUsage
from enrichment.application import EnrichPost, Limits

POSTS = json.loads((Path(__file__).parent / "fixtures/posts.json").read_text(encoding="utf-8"))
PHOTO = b"synthetic photo"


def event(name, text="Perro perdido.", photo=False):
    """What the mock Scraper sends."""
    url = "https://example.org/posts/" + name.replace(" ", "-").replace(",", "")
    post = str(uuid5(NAMESPACE_URL, url))
    images = [{"objectKey": f"raw-posts/{post}/1.jpg", "contentType": "image/jpeg", "sizeBytes": len(PHOTO),
               "sha256": hashlib.sha256(PHOTO).hexdigest()}] if photo else []
    return {"eventId": str(uuid5(NAMESPACE_URL, url + "/event")), "eventType": "RawPostScraped", "aggregateId": post,
            "occurredAt": "2026-12-28T15:00:00Z",
            "payload": {"schemaVersion": 1, "postId": post, "correlationId": str(uuid5(NAMESPACE_URL, url + "/run")),
                        "source": "synthetic-page", "sourceUrl": url, "text": text, "images": images, "sanitizerVersion": "1"}}


def body(event):
    return json.dumps(event, ensure_ascii=False).encode()


def fixture_event(row):
    return event(row["name"], row["text"], row["imageReply"] is not None)


class Provider:
    """Mock model. An answer can be a dictionary, a text or an exception; the last one repeats."""
    name = "mock-model"

    def __init__(self, text=(), image=()):
        self.replies = {"text": list(text), "image": list(image)}
        self.calls = []

    def _next(self, kind):
        self.calls.append(kind)
        replies = self.replies[kind]
        reply = replies.pop(0) if len(replies) > 1 else replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply)

    def read_text(self, text, timeout):
        return self._next("text")

    def look_at(self, images, timeout):
        return self._next("image")


class Images:
    content = PHOTO

    def read(self, key):
        return self.content


class Reports:
    """Mock of the proposed contract: the same key gives the same report."""

    def __init__(self, failures=()):
        self.failures, self.calls, self.reports = list(failures), [], {}

    def deliver(self, post, idempotency_key):
        self.calls.append(idempotency_key)
        failure = self.failures.pop(0) if self.failures else None
        if failure is not None and not getattr(failure, "after_saving", False):
            raise failure
        reference = self.reports.setdefault(idempotency_key, (f"report-{len(self.reports) + 1}", post))[0]
        if failure is not None:
            raise failure
        return reference


class Clock:
    def __init__(self):
        self.moment = datetime(2026, 12, 28, 22, 0, tzinfo=UTC)

    def now(self):
        return self.moment

    def advance(self, seconds):
        self.moment += timedelta(seconds=seconds)


class World:
    def __init__(self, provider, reports=None, limits=Limits()):
        self.provider, self.reports, self.clock = provider, reports or Reports(), Clock()
        self.posts, self.images = MemoryPosts(), Images()
        self.queue = MemoryQueue(EnrichPost(provider, self.images, self.posts, self.reports, MemoryUsage(), self.clock, limits))

    def send(self, *events):
        for item in events:
            self.queue.publish(item if isinstance(item, bytes) else body(item))
        self.queue.run()
        return self
