import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from jsonschema import Draft202012Validator, FormatChecker

from dedup.domain import text_hash
from dedup.evaluate import picture
from dedup.image_hashes import hashes

ROOT = Path(__file__).resolve().parents[3]
CASES = json.loads((Path(__file__).parent / "fixtures/cases.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)
ASSESSED = Draft202012Validator(json.loads((ROOT / "contracts/events/deduplication/v1/schema.json").read_text(encoding="utf-8")),
                                format_checker=FormatChecker())
TEXT = "Se perdió mi perrita café de tamaño mediano en el parque La Carolina, lleva un collar rojo."


class Embedder:
    """Counts words: the same words give the same vector. It only replaces the model where its quality does not matter."""
    name, dimensions = "test:words:1", 32

    def __init__(self, name=name):
        self.name, self.calls = name, 0

    def embed(self, text):
        from dedup.domain import plain
        self.calls += 1
        vector = [0.01] * self.dimensions
        for word in plain(text).split():
            vector[uuid5(NAMESPACE_URL, word).int % self.dimensions] += 1
        return vector


class Images:
    def __init__(self):
        self.contents, self.failure = {}, None

    def read(self, *reference):
        if self.failure:
            raise self.failure
        return self.contents.get(reference[-1])


class Places:
    """Knows the places of the cases."""
    def locate(self, place):
        return tuple(CASES["places"][place]) if place in CASES["places"] else None


class Publisher:
    def __init__(self, failure=None):
        self.events, self.failure = [], failure

    def publish(self, event):
        if self.failure:
            raise self.failure
        ASSESSED.validate(event)
        self.events.append(event)


def field(value, confidence=0.95):
    if value is None:
        return {"value": None, "source": "NONE", "confidence": 0, "evidence": None}
    return {"value": value, "source": "AI", "confidence": confidence, "evidence": {"kind": "TEXT", "quote": "evidence"}}


def post(name, text=TEXT, days=0, picture_name=None, images=None, source=None, reasons=(), **changes):
    """A `post.enriched` payload. Its picture is stored in `images`."""
    post_id = str(uuid5(NAMESPACE_URL, name))
    photos = []
    if picture_name:
        content = picture(picture_name)
        sha = hashes(content).sha256
        photos = [{"objectKey": f"raw-posts/{sha}.jpg", "contentType": "image/jpeg", "sizeBytes": len(content), "sha256": sha}]
        if images is not None:
            images.contents[photos[0]["objectKey"]] = content
    animal = {"type": "LOST", "species": "DOG", "sex": "FEMALE", "size": "Mediano", "colors": ["café"], "ageRange": None,
              "location": "La Carolina", "description": text} | changes
    return {"schemaVersion": 1, "postId": post_id, "correlationId": str(uuid4()),
            "source": source or {"platform": "FACEBOOK", "type": "GROUP", "monitored": True, "name": "Mascotas de ejemplo"},
            "sourceUrl": f"https://www.facebook.com/groups/1/posts/{name}/", "sharedIn": [{
                "name": "Otro grupo", "url": f"https://www.facebook.com/groups/2/posts/{name}/", "sharedAt": moment(days)}],
            "postedAt": moment(days), "status": "NEEDS_REVIEW" if reasons else "READY", "reviewReasons": list(reasons),
            "relevance": {"relevant": True, "confidence": 0.95}, "animal": {key: field(value) for key, value in animal.items()},
            "images": photos, "textHash": text_hash(text), "models": ["mock"], "enrichedAt": moment(days)}


def moment(days=0):
    return (NOW + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def enriched_event(payload):
    return json.dumps({"eventId": str(uuid4()), "eventType": "post.enriched", "aggregateId": payload["postId"], "occurredAt": payload["enrichedAt"],
                       "payload": payload}).encode()


def report_event(name, version=0, kind="ReportCreated", status="PUBLISHED", days=0, image_ids=(), **changes):
    """An event of the topic that Reports already publishes."""
    report_id = str(uuid5(NAMESPACE_URL, name))
    report = {"id": report_id, "type": "LOST", "species": "DOG", "sex": "FEMALE", "colors": ["Café"], "size": "Mediano", "ageRange": "Adulto",
              "description": TEXT, "latitude": -0.18, "longitude": -78.48, "locality": "Quito", "status": status, "createdAt": moment(days),
              "updatedAt": moment(days), "validUntil": moment(days + 30),
              "images": [{"id": image, "contentType": "image/jpeg", "publicDisplay": True} for image in image_ids]} | changes
    payload = {"reportId": report_id, "schemaVersion": 2, "aggregateVersion": version, "report": report}
    if status != "PUBLISHED":
        for hidden in ("description", "latitude", "longitude"):
            del report[hidden]
        reason = "REMOVED" if status == "REMOVED" else "REUNITED"
        report.update(images=[], closedAt=moment(days), closureReason=reason)
        payload.update(reason=reason, closedAt=moment(days))
    return json.dumps({"eventId": str(uuid4()), "eventType": kind, "aggregateId": report_id, "occurredAt": moment(days), "payload": payload}).encode()
