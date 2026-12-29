"""Measures the rules on labelled cases: python -m dedup.evaluate cases.json [--sweep]

The thresholds are chosen on the `calibration` half and judged on the `validation` half. Synthetic cases show that the rules behave as intended.
They do not show how they behave with real posts, so they are not enough to enable automatic publication."""
import argparse
import json
import random
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from PIL import Image, ImageDraw

from .domain import Item, Kind, Result, colors, size, text_hash
from .image_hashes import hashes
from .matching import Rules, compare, decide
from .policy import Action, Policy, recommend

START = datetime(2026, 12, 1, 12, tzinfo=UTC)
RIGHT = {"EXACT": {Result.EXACT_DUPLICATE}, "DUP": {Result.PROBABLE_DUPLICATE}, "UNCERTAIN": {Result.PROBABLE_DUPLICATE},
         "RELATED": {Result.RELATED}, "NEW": {Result.NEW}}


def picture(name: str) -> bytes:
    """An invented picture for each name. `~` gives the same one with another size and compression."""
    draw_with = random.Random(name.rstrip("~"))
    image = Image.new("RGB", (640, 480), tuple(draw_with.randrange(256) for _ in range(3)))
    draw = ImageDraw.Draw(image)
    for _ in range(14):
        x, y = draw_with.randrange(560), draw_with.randrange(400)
        draw.ellipse((x, y, x + draw_with.randrange(60, 320), y + draw_with.randrange(60, 260)), fill=tuple(draw_with.randrange(256) for _ in range(3)))
    output = BytesIO()
    if name.endswith("~"):
        image = image.resize((400, 300))
    image.save(output, "JPEG", quality=60 if name.endswith("~") else 85)
    return output.getvalue()


def item(row: dict, places: dict) -> Item:
    latitude, longitude = places.get(row["place"], (None, None))
    return Item(kind=Kind(row.get("kind", "EXTERNAL")), ref_id=uuid5(NAMESPACE_URL, row["id"]), type=row["type"], species=row["species"], sex=row["sex"],
                size=size(row["size"]), colors=colors(row["colors"]), happened_at=START + timedelta(days=row["day"]), place=row["place"],
                latitude=latitude, longitude=longitude, text=row["text"], text_hash=text_hash(row["text"]),
                images=(hashes(picture(row["image"])),) if row["image"] else ())


def _cosine(one, other) -> float:
    norm = (sum(a * a for a in one) * sum(b * b for b in other)) ** 0.5
    return sum(a * b for a, b in zip(one, other)) / norm


class Cases:
    def __init__(self, data: dict, embedder):
        self.rows = [row for row in data["posts"] if row["expected"] != "IRRELEVANT"]  # those never leave Enrichment
        self.known = [item(row, data["places"]) for row in data["known"]]
        self.posts = {row["id"]: item(row, data["places"]) for row in self.rows}
        vectors = {one.ref_id: embedder.embed(one.text) for one in (*self.known, *self.posts.values())}
        self.similar = {(post.ref_id, other.ref_id): _cosine(vectors[post.ref_id], vectors[other.ref_id])
                        for post in self.posts.values() for other in self.known}

    def verdict(self, row: dict, rules: Rules):
        post = self.posts[row["id"]]
        return decide([match for other in self.known if (match := compare(post, other, self.similar[post.ref_id, other.ref_id], rules))])

    def measure(self, rules: Rules, split: str | None = None) -> dict:
        found, wrong, confusion = Counter(), [], Counter()
        for row in self.rows:
            if split and row["split"] != split:
                continue
            verdict = self.verdict(row, rules)
            target = uuid5(NAMESPACE_URL, row["match"]) if row["match"] else None
            action = recommend(verdict, _enriched(row), row["place"] is not None, True, Policy(enabled=True)).action
            first = verdict.matches[0].other.ref_id if verdict.matches else None
            repeated = row["expected"] in ("EXACT", "DUP", "UNCERTAIN")
            confusion[row["expected"], str(verdict.result)] += 1
            found["cases"] += 1
            found["right"] += verdict.result in RIGHT[row["expected"]] and first == target
            found["duplicates"] += repeated
            found["duplicates_noticed"] += repeated and verdict.result in (Result.EXACT_DUPLICATE, Result.PROBABLE_DUPLICATE) and first == target
            found["duplicates_published"] += repeated and action is Action.PUBLISH
            found["wrong_merges"] += action is Action.ADD_SOURCE and (row["expected"] != "EXACT" or first != target)
            found["others"] += not repeated
            found["others_strong"] += not repeated and any(match.result is not Result.RELATED and match.band == "STRONG" for match in verdict.matches)
            found["others_to_review"] += not repeated and action is Action.REVIEW
            if verdict.result not in RIGHT[row["expected"]] or first != target:
                wrong.append((row["id"], row["expected"], str(verdict.result), verdict.matches[0].score if verdict.matches else None))
        return {**found, "wrong": wrong, "confusion": {f"{a} -> {b}": count for (a, b), count in sorted(confusion.items())}}


def _enriched(row: dict) -> dict:
    sure = {"value": "x", "confidence": 0.95}
    return {"reviewReasons": [f"unknown_{name}" for name in ("type", "species") if row[name] is None], "relevance": {"relevant": True, "confidence": 0.95},
            "animal": {"type": sure, "species": sure, "description": sure}}


def cost(result: dict) -> tuple:
    """A second report or a wrong merge is worse than asking a person."""
    return result["wrong_merges"], result["duplicates_published"], result["others_strong"], result["others_to_review"], -result["right"]


def main() -> None:
    from .adapters.embeddings import LocalEmbedder
    parser = argparse.ArgumentParser()
    parser.add_argument("cases", type=Path)
    parser.add_argument("--sweep", action="store_true", help="compare thresholds on the calibration half")
    args = parser.parse_args()
    cases = Cases(json.loads(args.cases.read_text(encoding="utf-8")), LocalEmbedder())
    if args.sweep:
        options = [replace(Rules(), strong=strong / 100, weak=weak / 100, related=related / 100) for strong in range(60, 95, 3)
                   for weak in range(40, 80, 3) if weak < strong for related in (50, 60, 70)]
        ranked = sorted(((cost(cases.measure(rules, "calibration")), rules) for rules in options), key=lambda row: row[0])
        best = [rules for price, rules in ranked if price == ranked[0][0]]
        print(f"{len(best)} equal options. cost {ranked[0][0]}")
        for name in ("strong", "weak", "related"):
            print(name, sorted({getattr(rules, name) for rules in best}))
    for split in ("calibration", "validation"):
        print(split, json.dumps(cases.measure(Rules(), split), indent=1))


if __name__ == "__main__":
    main()
