"""Reads the events. `schemas` has copies of contracts/events, and a test fails when they differ."""
import json
from datetime import datetime
from functools import lru_cache
from importlib import resources
from uuid import UUID

from jsonschema import Draft202012Validator, FormatChecker

from .domain import PLACEHOLDER, Item, Kind, SourceReference, colors, size, text_hash
from .ports import PermanentFailure


@lru_cache
def schema(name: str) -> Draft202012Validator:
    content = (resources.files(__package__) / "schemas" / f"{name}.json").read_text(encoding="utf-8")
    return Draft202012Validator(json.loads(content), format_checker=FormatChecker())


def _parse(body: bytes) -> dict:
    try:
        value = json.loads(body)
    except ValueError:
        raise PermanentFailure("invalid_message not_json") from None
    if not isinstance(value, dict):
        raise PermanentFailure("invalid_message not_an_object")
    return value


def _check(event: dict, name: str) -> None:
    error = next(schema(name).iter_errors(event), None)
    if error is not None:  # the rule and never the content
        raise PermanentFailure(f"invalid_message {error.validator}")


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value)


def enriched(body: bytes) -> dict:
    event = _parse(body)
    _check(event, "enrichment-v1")
    if event["aggregateId"] != event["payload"]["postId"]:
        raise PermanentFailure("invalid_message aggregate")
    return event["payload"]


def external_item(post: dict) -> Item:
    animal = {name: field["value"] for name, field in post["animal"].items()}
    quotes = [field["evidence"]["quote"] for field in post["animal"].values() if field["evidence"] and field["evidence"]["quote"]]
    source, url = post["source"], post["sourceUrl"]
    references = [SourceReference(source["platform"], source["type"], url, source.get("name"), _time(post["postedAt"]))]
    references += [SourceReference(source["platform"], "SHARE", share["url"], share["name"], _time(share["sharedAt"]))
                   for share in post["sharedIn"] if share["url"] != url]
    return Item(
        kind=Kind.EXTERNAL, ref_id=UUID(post["postId"]), type=animal["type"], species=animal["species"], sex=animal["sex"],
        size=size(animal["size"]), colors=colors(animal["colors"]), happened_at=_time(post["postedAt"]), place=animal["location"],
        text=PLACEHOLDER.sub(" ", animal["description"] or ". ".join(dict.fromkeys(quotes))).strip(), text_hash=post["textHash"], sources=tuple(references))


class NativeChange:
    """A change of a report of HuellaMap, from the Kafka events that already exist."""

    def __init__(self, event: dict):
        payload = event["payload"]
        report = payload["report"]
        self.version, self.status = payload["aggregateVersion"], report["status"]
        self.report_id = UUID(report["id"])
        self.image_ids = [image["id"] for image in report["images"]]
        text = report.get("description") or ""
        self.item = Item(
            kind=Kind.NATIVE, ref_id=self.report_id, type=report["type"], species=report["species"],
            sex=None if report["sex"] == "UNKNOWN" else report["sex"], size=size(report["size"]), colors=colors(report["colors"]),
            happened_at=_time(report["createdAt"]), place=report.get("locality"), latitude=report.get("latitude"),
            longitude=report.get("longitude"), text=text, text_hash=text_hash(text), active=self.status == "PUBLISHED")


def native(body: bytes) -> NativeChange | None:
    """None for the events that carry no usable state (version 1 and unknown types) and for the reports that Reports published
    from an external post: the post is already in the index and would be a duplicate of itself."""
    event = _parse(body)
    payload = event.get("payload")
    if not isinstance(payload, dict) or "schemaVersion" not in payload:
        return None
    if event.get("eventType") not in ("ReportCreated", "ReportUpdated", "ReportClosed", "ReportSnapshot"):
        return None
    _check(event, "reports-v2")
    if "origin" in payload:
        return None
    return NativeChange(event)
