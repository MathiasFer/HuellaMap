"""Validate canonical fixtures and optional Kafka JSON Lines captured by the isolated E2E."""
import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).parent


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def validate(event, version):
    schema = load(ROOT / version / "schema.json")
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(event)
    payload = event["payload"]
    assert payload["reportId"] == event["aggregateId"]
    if version != "v2":
        return
    report = payload["report"]
    assert report["id"] == event["aggregateId"]
    time_field = {"ReportCreated": "createdAt", "ReportUpdated": "updatedAt", "ReportClosed": "closedAt"}.get(
        event["eventType"]
    )
    if time_field:
        assert event["occurredAt"] == report[time_field]
    if event["eventType"] == "ReportClosed":
        assert payload["closedAt"] == report["closedAt"]
        assert payload["reason"] == report["closureReason"]


def validate_negative_cases():
    schema = load(ROOT / "v2" / "schema.json")
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    for mutate in (
        lambda payload: payload.update(schemaVersion=3),
        lambda payload: payload.update(schemaVersion="2"),
        lambda payload: payload["report"].update(publisherId="synthetic-private-id"),
        lambda payload: payload["report"]["images"][0].pop("publicDisplay"),
        lambda payload: payload["report"]["images"][0].update(publicDisplay=False),
    ):
        event = load(ROOT / "v2" / "created.json")
        mutate(event["payload"])
        assert not validator.is_valid(event)
    external = load(ROOT / "v2" / "created-external.json")
    for origin in (None, {"kind": "EXTERNAL"}, {"kind": "NATIVE", "postId": external["aggregateId"]},
                   {"kind": "EXTERNAL", "postId": "invalid"},
                   {"kind": "EXTERNAL", "postId": external["aggregateId"], "email": "synthetic"}):
        external["payload"]["origin"] = origin
        assert not validator.is_valid(external)
    closure = load(ROOT / "v2" / "closed.json")
    closure["payload"].pop("closedAt")
    assert not validator.is_valid(closure)


def main(captures=()):
    for directory in ("v1", "v2", "webhook"):
        Draft202012Validator.check_schema(load(ROOT / directory / "schema.json"))
        for fixture in sorted((ROOT / directory).glob("*.json")):
            if fixture.name != "schema.json":
                validate(load(fixture), directory)
    validate_negative_cases()
    for capture in captures:
        for line in Path(capture).read_text(encoding="utf-8").splitlines():
            validate(json.loads(line), "v2")
    print("Canonical event schemas and examples validated.")


if __name__ == "__main__":
    main(sys.argv[1:])
