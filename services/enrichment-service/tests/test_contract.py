"""The draft schema and the code must accept and reject the same messages."""
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from enrichment.contract import InvalidMessage, parse
from support import POSTS, body, event, fixture_event

CONTRACT = Path(__file__).resolve().parents[3] / "contracts/events/scraper/v1"
SCHEMA = Draft202012Validator(json.loads((CONTRACT / "schema.json").read_text(encoding="utf-8")), format_checker=FormatChecker())


def accepted(message):
    try:
        parse(body(message))
        return True
    except InvalidMessage:
        return False


def test_the_example_of_the_contract():
    example = json.loads((CONTRACT / "raw-post.json").read_text(encoding="utf-8"))
    assert SCHEMA.is_valid(example) and accepted(example)


@pytest.mark.parametrize("row", POSTS, ids=lambda row: row["name"])
def test_the_fixtures_follow_the_contract(row):
    assert SCHEMA.is_valid(fixture_event(row)) and accepted(fixture_event(row))


@pytest.mark.parametrize("change", [
    {"schemaVersion": 2}, {"schemaVersion": "1"}, {"author": "x"}, {"phone": "x"}, {"comments": []}, {"postId": "1"},
    {"sourceUrl": "http://example.org/1"}, {"sourceUrl": "https://example.org/1?user=2"}, {"source": "Some Page"},
    {"text": " "}, {"text": "x" * 5001}, {"text": None}, {"images": None}, {"postedAt": None}, {"postedAt": "yesterday"},
    {"postedAt": "2026-12-28T10:00:00"}, {"sanitizerVersion": ""}, {"images": [{"url": "https://example.org/1.jpg"}]}], ids=str)
def test_both_reject(change):
    message = event("invalid")
    message["payload"].update(change)
    assert not SCHEMA.is_valid(message) and not accepted(message)


@pytest.mark.parametrize("name", ["schemaVersion", "postId", "correlationId", "source", "sourceUrl", "text", "images", "sanitizerVersion"])
def test_both_require(name):
    message = event("incomplete")
    del message["payload"][name]
    assert not SCHEMA.is_valid(message) and not accepted(message)


def test_the_aggregate_must_be_the_post():
    message = event("other")
    message["aggregateId"] = message["eventId"]
    assert not accepted(message)  # JSON Schema cannot compare two fields
