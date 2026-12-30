"""Validate every versioned shared event schema and checked-in fixture."""
import argparse
from copy import deepcopy
from pathlib import Path
from uuid import UUID, uuid5

from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from reports.validate import load, main as validate_reports

ROOT = Path(__file__).resolve().parent


def validate_assessment(event):
    """Check invariants of the current HM-72 producer during draft review."""
    payload = event["payload"]
    post = payload["post"]
    if (payload["postId"], payload["correlationId"]) != (post["postId"], post["correlationId"]):
        raise ValueError("Assessment identity differs from the embedded enrichment")
    expected = uuid5(UUID(payload["postId"]), f"post.assessed:{payload['revision']}")
    if UUID(event["eventId"]) != expected:
        raise ValueError("Assessment ID does not match the post and revision")


def check_assessment_examples(event):
    validate_assessment(event)
    for mutate in (
        lambda payload: payload.update(revision=payload["revision"] + 1),
        lambda payload: payload["post"].update(correlationId="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
    ):
        invalid = deepcopy(event)
        mutate(invalid["payload"])
        try:
            validate_assessment(invalid)
        except ValueError:
            continue
        raise ValueError("An inconsistent assessment was accepted")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, help="Previous contracts/events directory to check fixture compatibility.")
    args = parser.parse_args()
    validate_reports()
    if args.baseline:
        for previous in args.baseline.glob("*/*/schema.json"):
            if not (ROOT / previous.relative_to(args.baseline)).is_file():
                raise ValueError(f"Existing schema removed: {previous.relative_to(args.baseline)}")
    for path in sorted(ROOT.glob("*/*/schema.json")):
        schema = load(path)
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema, format_checker=FormatChecker())
        fixtures = [p for p in path.parent.glob("*.json") if p != path]
        relative = path.parent.relative_to(ROOT)
        if not fixtures:
            raise ValueError(f"No examples for {relative}")
        if args.baseline:
            fixtures.extend(p for p in (args.baseline / relative).glob("*.json") if p.name != "schema.json")
        for fixture in fixtures:
            event = load(fixture)
            try:
                validator.validate(event)
            except ValidationError as error:
                raise ValueError(f"Fixture rejected: {relative}/{fixture.name} at {error.json_path}") from None
            if relative.parts[0] == "reports":
                continue
            if relative.parts[0] in {
                "scraper", "enrichment", "deduplication",
            } and event["aggregateId"] != event["payload"]["postId"]:
                raise ValueError(f"Aggregate identity mismatch: {fixture.name}")
            for field in ("author", "email", "phone", "comments"):
                invalid = deepcopy(event)
                # The telemetry has no envelope.
                invalid.get("payload", invalid)[field] = "synthetic-private-field"
                if validator.is_valid(invalid):
                    raise ValueError(f"Private field accepted: {relative}/{field}")
            if relative.parts[0] == "deduplication" and event["eventType"] == "post.assessed":
                check_assessment_examples(event)
        print(f"{relative}: {len(fixtures)} fixtures validated")


if __name__ == "__main__":
    main()
