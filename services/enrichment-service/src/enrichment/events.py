"""Builds `post.enriched` v1, the input of deduplication (HM-72). Provisional: HM-54 owns the final schema."""
from uuid import uuid5

from .domain import EnrichedPost


def post_enriched(post: EnrichedPost) -> dict:
    data = post.model_dump(mode="json")
    return {
        "eventId": str(uuid5(post.postId, "post.enriched:1")),  # a second publication is the same event
        "eventType": "post.enriched", "aggregateId": data["postId"], "occurredAt": data["enrichedAt"],
        "payload": {"schemaVersion": 1, **data, "sourceUrl": data["sourceUrl"]["value"],
                    "postedAt": data["postedAt"]["value"]}}
