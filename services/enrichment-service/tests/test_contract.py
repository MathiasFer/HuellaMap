"""The draft schema and the code must accept and reject the same messages."""
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from enrichment.contract import InvalidMessage, parse
from support import POSTS, Provider, World, body, event, fixture_event

CONTRACT = Path(__file__).resolve().parents[3] / "contracts/events"


def schema(name):
    return Draft202012Validator(json.loads((CONTRACT / name / "v1/schema.json").read_text(encoding="utf-8")), format_checker=FormatChecker())


SCHEMA, ENRICHED = schema("scraper"), schema("enrichment")


def accepted(message):
    try:
        parse(body(message))
        return True
    except InvalidMessage:
        return False


def test_the_example_of_the_contract():
    example = json.loads((CONTRACT / "scraper/v1/post-collected.json").read_text(encoding="utf-8"))
    assert SCHEMA.is_valid(example) and accepted(example)


@pytest.mark.parametrize("row", POSTS, ids=lambda row: row["name"])
def test_the_fixtures_follow_the_contract(row):
    assert SCHEMA.is_valid(fixture_event(row)) and accepted(fixture_event(row))


GROUP = event("x")["payload"]["source"]


@pytest.mark.parametrize("change", [
    {"schemaVersion": 2}, {"schemaVersion": "1"}, {"author": "x"}, {"phone": "x"}, {"comments": []}, {"postId": "1"},
    {"sourceUrl": "http://example.org/1"}, {"sourceUrl": "https://example.org/1?user=2"}, {"source": "Some Page"},
    {"source": GROUP | {"type": "PROFILE"}}, {"source": GROUP | {"name": None}}, {"source": GROUP | {"monitored": "yes"}},
    {"source": GROUP | {"authorId": "1"}}, {"sharedIn": None}, {"sharedIn": [{"name": "x", "url": "https://example.org/1"}]},
    {"text": " "}, {"text": "x" * 5001}, {"text": None}, {"textTruncated": "no"}, {"images": None}, {"imageCount": -1}, {"imageCount": True},
    {"postedAt": None}, {"postedAt": "yesterday"}, {"postedAt": "2026-12-28T10:00:00"}, {"sanitizer": {"version": "", "redacted": []}},
    {"sanitizer": {"version": "2", "redacted": ["0991234567"]}}, {"sanitizer": {"version": "2", "redacted": ["PHONE", "PHONE"]}},
    {"images": [{"url": "https://example.org/1.jpg"}]},
    {"images": [{"objectKey": "incoming/1.jpg", "contentType": "image/jpeg", "sizeBytes": 1, "sha256": "0" * 64}]}], ids=str)
def test_both_reject(change):
    message = event("invalid")
    message["payload"].update(change)
    assert not SCHEMA.is_valid(message) and not accepted(message)


@pytest.mark.parametrize("name", sorted(event("x")["payload"]))
def test_both_require(name):
    message = event("incomplete")
    del message["payload"][name]
    assert not SCHEMA.is_valid(message) and not accepted(message)


def test_a_profile_without_a_name_is_accepted():
    message = event("profile")
    message["payload"]["source"] = {"platform": "FACEBOOK", "type": "PROFILE", "monitored": False}
    assert SCHEMA.is_valid(message) and accepted(message)


@pytest.mark.parametrize("row", [row for row in POSTS if row["outcome"] == "published"], ids=lambda row: row["name"])
def test_the_output_follows_its_contract(row):
    [sent] = World(Provider([row["textReply"]], [row["imageReply"]])).send(fixture_event(row)).publisher.events.values()
    ENRICHED.validate(sent)
    assert sent["payload"]["sourceUrl"] == fixture_event(row)["payload"]["sourceUrl"] and len(sent["payload"]["sharedIn"]) == 1
    sent["payload"]["embedding"] = [0.1]  # belongs to HM-72
    assert not ENRICHED.is_valid(sent)


def test_the_aggregate_must_be_the_post():
    message = event("other")
    message["aggregateId"] = message["eventId"]
    assert not accepted(message)  # JSON Schema cannot compare two fields
