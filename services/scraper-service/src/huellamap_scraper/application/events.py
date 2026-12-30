"""Builds `post.collected` v1. Provisional: HM-54 owns the final schema (contracts/events/scraper)."""
from datetime import UTC, datetime
from uuid import UUID, uuid4

from ..domain import identity
from ..domain.models import Post, SourceType

EVENT_TYPE = "post.collected"
MAX_TEXT = 5000
MAX_IMAGES = 5
MAX_SHARES = 20


def _time(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _shorten(text: str) -> str:
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT].rsplit(" ", 1)[0]


def post_collected(post: Post, run_id: UUID, now: datetime) -> dict | None:
    """None when there is nothing to analyse: no text and no stored image."""
    stored = [image for image in post.images if image.storage_key and image.sha256]
    if not post.description.strip() and not stored:
        return None
    source = {"platform": post.platform, "type": str(post.source_type), "monitored": post.is_monitored_source}
    if post.source_type is SourceType.GROUP and post.source_name:
        source["name"] = post.source_name[:120]
    post_id = str(identity.post_uuid(post))
    return {
        "eventId": str(uuid4()), "eventType": EVENT_TYPE, "aggregateId": post_id, "occurredAt": _time(now),
        "payload": {
            "schemaVersion": 1, "postId": post_id, "correlationId": str(run_id), "source": source,
            "sourceUrl": post.post_url, "postedAt": _time(post.published_at), "collectedAt": _time(post.collected_at),
            "sharedIn": [{"name": share.source_name[:120], "url": share.post_url, "sharedAt": _time(share.published_at)}
                         for share in post.shared_in[:MAX_SHARES]],
            "text": _shorten(post.description), "textTruncated": len(post.description) > MAX_TEXT,
            "images": [{"objectKey": image.storage_key, "contentType": "image/jpeg", "sizeBytes": image.size_bytes,
                        "sha256": image.sha256} for image in stored[:MAX_IMAGES]],
            "imageCount": len(post.images),
            "sanitizer": {"version": identity.VERSION, "redacted": post.sensitive_info_types},
        },
    }
