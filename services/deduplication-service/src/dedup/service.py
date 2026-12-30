"""The two inputs: posts to assess and changes of the native reports."""
import logging
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid5

from .contracts import NativeChange, external_item
from .domain import Item, Kind, Result
from .image_hashes import hashes
from .matching import Match, Rules, Verdict, compare, confirm_root, decide
from .policy import Policy, recommend
from .ports import Embedder, Geocoder, ImageSource

log = logging.getLogger(__name__)
MAX_MATCHES = 10


def _time(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Deduplicator:
    def __init__(self, index, embedder: Embedder, post_images: ImageSource, report_images: ImageSource | None, geocoder: Geocoder | None,
                 rules: Rules = Rules(), policy: Policy = Policy()):
        self.index, self.embedder, self.post_images, self.report_images = index, embedder, post_images, report_images
        self.geocoder, self.rules, self.policy = geocoder, rules, policy

    def assess(self, post: dict) -> bool:
        """False when the post was already assessed. The slow work is done before the lock."""
        post_id = UUID(post["postId"])
        if self.index.last_event(post_id):
            return False
        contents = [self.post_images.read(image["objectKey"]) for image in post["images"]]
        item = external_item(post)
        place = self.geocoder.locate(item.place) if self.geocoder and item.place else None
        item = replace(item, images=tuple(hashes(content) for content in contents if content is not None),
                       latitude=place[0] if place else None, longitude=place[1] if place else None)
        embedding = self._embed(item)
        with self.index.exclusive():
            if self.index.last_event(post_id):  # another worker was faster
                return False
            verdict = decide(self._matches(item, embedding))
            item = replace(item, canonical=verdict.canonical)
            self.index.put(item, embedding)
            self.index.add_assessment(self._event(post, item, verdict, 1, None not in contents))
        return True

    def synchronize(self, change: NativeChange) -> bool:
        """False for an event that is older than what the index has: Kafka can repeat them and backfills can overlap."""
        known = self.index.version(change.item)
        if known is not None and known >= change.version:
            return False
        item, embedding = change.item, None
        if item.active:
            contents = [self.report_images.read(str(change.report_id), image) for image in change.image_ids] if self.report_images else []
            item = replace(item, images=tuple(hashes(content) for content in contents if content is not None))
            embedding = self._embed(item)
        with self.index.exclusive():
            known = self.index.version(item)
            if known is not None and known >= change.version:
                return False
            if not item.active:
                self.index.close(item, change.version, removed=change.status == "REMOVED")
                return True
            self.index.put(item, embedding, change.version)
            self._reassess(item, embedding)
        return True

    def _reassess(self, report: Item, embedding) -> None:
        """A person reported a case that was already imported. A new revision warns about it; nothing is merged here."""
        for post, similarity in self.index.candidates(report, embedding, self.rules, only=Kind.EXTERNAL):
            match = compare(post, report, similarity, self.rules, self.index.generic_images(post))
            if post.canonical or match is None or match.result not in (Result.EXACT_DUPLICATE, Result.PROBABLE_DUPLICATE):
                continue
            last = self.index.last_event(post.ref_id)
            if last is None or any(row["id"] == str(report.ref_id) and row["result"] == match.result for row in last["payload"]["matches"]):
                continue
            matches = tuple(sorted([match, *self._matches(post, self.index.embedding(post), skip=report)], key=lambda row: -row.score))
            verdict = Verdict(Result.PROBABLE_DUPLICATE, (match, *(row for row in matches if row is not match)), None)
            self.index.add_assessment(self._event(last["payload"]["post"], post, verdict, last["payload"]["revision"] + 1, True,
                                                  ("native_report_arrived",)))

    def _embed(self, item: Item) -> list[float] | None:
        return self.embedder.embed(item.text) if item.text.strip() else None

    def _matches(self, item: Item, embedding, skip: Item | None = None) -> list[Match]:
        generic = self.index.generic_images(item)
        found = (compare(item, other, similarity, self.rules, generic) for other, similarity in self.index.candidates(item, embedding, self.rules)
                 if skip is None or other.ref_id != skip.ref_id)
        return [confirm_root(match, item, self.index.get(*match.other.canonical), self.rules) if match.other.canonical else match
                for match in found if match]

    def _event(self, post: dict, item: Item, verdict: Verdict, revision: int, images_checked: bool, extra: tuple[str, ...] = ()) -> dict:
        located = item.latitude is not None
        advice = recommend(verdict, post, item, images_checked, self.policy)
        now = _time(datetime.now(UTC))
        sources = self.index.sources(verdict.canonical or (item.kind, item.ref_id))
        return {
            "eventId": str(uuid5(item.ref_id, f"post.assessed:{revision}")), "eventType": "post.assessed", "aggregateId": str(item.ref_id),
            "occurredAt": now, "payload": {
                "schemaVersion": 1, "postId": str(item.ref_id), "correlationId": post["correlationId"], "revision": revision,
                "result": verdict.result, "duplicateOf": {"kind": verdict.canonical[0], "id": str(verdict.canonical[1])} if verdict.canonical else None,
                "matches": [{"kind": match.other.kind, "id": str(match.other.ref_id), "result": match.result, "band": match.band,
                             "score": match.score, "signals": match.signals, "conflicts": list(match.conflicts)}
                            for match in verdict.matches[:MAX_MATCHES]],
                "recommendation": advice.action, "eligibleAction": advice.eligible, "reasons": [*advice.reasons, *extra],
                "versions": {"rules": self.rules.version, "policy": self.policy.version, "embeddingModel": self.embedder.name},
                "location": {"latitude": round(item.latitude, 3), "longitude": round(item.longitude, 3)} if located else None,
                "sources": [{"platform": source.platform, "type": source.type, "url": source.url, "publishedAt": _time(source.published_at),
                             **({"name": source.name} if source.name else {})} for source in sources[:50]],
                "post": post}}
