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
    """What the Scraper sends."""
    url = "https://www.facebook.com/groups/1/posts/" + name.replace(" ", "-").replace(",", "")
    post, sha = str(uuid5(NAMESPACE_URL, url)), hashlib.sha256(PHOTO).hexdigest()
    images = [{"objectKey": f"raw-posts/{sha}.jpg", "contentType": "image/jpeg", "sizeBytes": len(PHOTO), "sha256": sha}] if photo else []
    return {"eventId": str(uuid5(NAMESPACE_URL, url + "/event")), "eventType": "post.collected", "aggregateId": post,
            "occurredAt": "2026-12-28T15:00:00Z",
            "payload": {"schemaVersion": 1, "postId": post, "correlationId": str(uuid5(NAMESPACE_URL, url + "/run")),
                        "source": {"platform": "FACEBOOK", "type": "GROUP", "monitored": True, "name": "Mascotas de ejemplo"},
                        "sourceUrl": url, "postedAt": "2026-12-28T14:30:00Z", "collectedAt": "2026-12-28T14:40:00Z",
                        "sharedIn": [{"name": "Otro grupo", "url": url + "/shared", "sharedAt": "2026-12-28T14:35:00Z"}],
                        "text": text, "textTruncated": False, "images": images, "imageCount": len(images),
                        "sanitizer": {"version": "2", "redacted": []}}}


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


class Publisher:
    """Mock of the next stage: the same event has one effect."""

    def __init__(self, failures=()):
        self.failures, self.calls, self.events = list(failures), [], {}

    def publish(self, event):
        self.calls.append(event["eventId"])
        failure = self.failures.pop(0) if self.failures else None
        if failure is None or getattr(failure, "after_saving", False):
            self.events.setdefault(event["eventId"], event)
        if failure is not None:
            raise failure


class Clock:
    def __init__(self):
        self.moment = datetime(2026, 12, 28, 22, 0, tzinfo=UTC)

    def now(self):
        return self.moment

    def advance(self, seconds):
        self.moment += timedelta(seconds=seconds)


class World:
    def __init__(self, provider, publisher=None, limits=Limits()):
        self.provider, self.publisher, self.clock = provider, publisher or Publisher(), Clock()
        self.posts, self.images = MemoryPosts(), Images()
        self.queue = MemoryQueue(EnrichPost(provider, self.images, self.posts, self.posts, self.publisher, MemoryUsage(), self.clock, limits))

    def send(self, *events):
        for item in events:
            self.queue.publish(item if isinstance(item, bytes) else body(item))
        self.queue.run()
        return self
