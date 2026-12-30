"""Compares two items. A similar meaning never confirms a duplicate. The same photo or text can, but only when the type, the dates, the place and
the state of the case agree: people publish the same photo again for another incident."""
import re
from dataclasses import dataclass, replace

from .domain import Band, Item, Kind, Result, kilometers, plain

RELATED_TYPES = {frozenset(pair) for pair in (("LOST", "FOUND"), ("LOST", "SIGHTED"), ("FOUND", "SIGHTED"))}


@dataclass(frozen=True)
class Rules:
    """The numbers come from `dedup.evaluate`. Change the version with them: every assessment records it."""
    version: str = "2"
    strong: float = 0.84
    weak: float = 0.72
    related: float = 0.6
    near_image: int = 6  # different bits of 64, in both hashes
    supported_text: float = 0.5  # what the text must agree to accept an image that only looks the same
    duplicate_days: int = 60
    confirm_days: int = 30  # later, the same photo or text can be about another incident
    confirm_sighting_days: int = 3
    related_days: int = 90
    near_km: float = 15
    far_km: float = 30


@dataclass(frozen=True)
class Match:
    other: Item
    result: Result
    band: Band
    score: float
    signals: dict
    conflicts: tuple[str, ...]


def _bits(one: int, other: int) -> int:
    return (one ^ other).bit_count()


def image_evidence(one: Item, other: Item, rules: Rules, generic: frozenset[str] = frozenset()) -> str | None:
    best = None
    for a in one.images:
        for b in other.images:
            if generic & {a.sha256, b.sha256}:
                continue  # a template or logo that many cases use
            if a.sha256 == b.sha256:
                return "IDENTICAL"
            if None not in (a.phash, b.phash, a.dhash, b.dhash) and _bits(a.phash, b.phash) <= rules.near_image \
                    and _bits(a.dhash, b.dhash) <= rules.near_image:
                best = "NEAR"
    return best


def _conflicts(one: Item, other: Item, km: float | None, days: float, rules: Rules) -> list[str]:
    found = []
    if one.species and other.species and one.species != other.species:
        found.append("species")
    if one.sex and other.sex and one.sex != other.sex:
        found.append("sex")
    if one.size and other.size and abs(int(one.size) - int(other.size)) == 2:
        found.append("size")
    if one.colors and other.colors and not one.colors & other.colors:
        found.append("colors")
    if km is not None and km > rules.far_km:
        found.append("distance")
    if days > rules.duplicate_days:
        found.append("date")
    return found


_RESOLVED = re.compile(r"\bya (aparecio|lo encontr|la encontr|(fue|esta|se encuentra) (encontrad|adoptad|en (su )?casa|con su (familia|duen))|tiene (casa|hogar|familia))"
                       r"|\b(caso cerrado|adoptad[oa] gracias|reunid[oa] con su (familia|duen))")
_AGAIN = re.compile(r"\b(se (volvio a (perder|escapar)|(perdio|escapo) (otra vez|de nuevo|nuevamente)))\b")


def resolved(item: Item) -> bool:
    """The text says that the case ended. Only common phrases: it can miss others."""
    return bool(_RESOLVED.search(plain(item.text)))


def contradictions(one: Item, other: Item, rules: Rules) -> list[str]:
    """Everything that stops the same photo or text from confirming a duplicate."""
    km, days = kilometers(one, other), abs((one.happened_at - other.happened_at).total_seconds()) / 86400
    found = _conflicts(one, other, km, days, rules)
    if None not in (one.type, other.type) and one.type != other.type:
        found.append("type")
    if "date" not in found and days > (rules.confirm_sighting_days if "SIGHTED" in (one.type, other.type) else rules.confirm_days):
        found.append("date")
    if "distance" not in found and km is not None and km > rules.near_km:
        found.append("distance")
    if not (one.active and other.active) or resolved(one) != resolved(other):
        found.append("status")
    if bool(_AGAIN.search(plain(one.text))) != bool(_AGAIN.search(plain(other.text))):
        found.append("incident")
    return found


def _same_place(one: Item, other: Item, km: float | None, rules: Rules) -> bool:
    return km <= rules.near_km if km is not None else bool(one.place and other.place and plain(one.place) == plain(other.place))


def _score(one: Item, other: Item, similarity: float | None, km: float | None, days: float, rules: Rules) -> float | None:
    """Average of what is known on both sides. Without a text there is no score."""
    if similarity is None:
        return None
    parts = [(0.45, min(1.0, max(0.0, (similarity - 0.3) / 0.5))), (0.1, max(0.0, 1 - days / rules.duplicate_days))]
    known = [one.sex == other.sex] if one.sex and other.sex else []
    known += [1 - abs(int(one.size) - int(other.size)) / 2] if one.size and other.size else []
    known += [len(one.colors & other.colors) / len(one.colors | other.colors)] if one.colors and other.colors else []
    # Few known characteristics are weak support, so they weigh less.
    if known:
        parts.append((0.1 * len(known), sum(known) / len(known)))
    if km is not None:
        parts.append((0.2, max(0.0, 1 - km / rules.near_km)))
    # What nobody knows counts as half of its weight against the result. The weights of everything known add up to 1.05.
    used = sum(weight for weight, _ in parts)
    return sum(weight * value for weight, value in parts) / (used + (1.05 - used) / 2)


def compare(new: Item, other: Item, similarity: float | None, rules: Rules = Rules(), generic: frozenset[str] = frozenset()) -> Match | None:
    """None when they have nothing to do with each other."""
    km, days = kilometers(new, other), abs((new.happened_at - other.happened_at).total_seconds()) / 86400
    image, same_text = image_evidence(new, other, rules, generic), bool(new.text_hash and new.text_hash == other.text_hash)
    conflicts, score = _conflicts(new, other, km, days, rules), _score(new, other, similarity, km, days, rules)
    signals = {"text": None if similarity is None else round(similarity, 3), "sameText": same_text, "image": image,
               "days": round(days, 1), "kilometers": None if km is None else round(km, 1)}
    hard = same_text or image == "IDENTICAL" or (image == "NEAR" and (similarity or 0) >= rules.supported_text)

    def match(result, band, value):
        return Match(other, result, band, round(value, 3), signals, tuple(conflicts))

    pair = frozenset((new.type, other.type))
    if None not in pair and len(pair) == 2:  # different types are never one report
        if hard or image:
            # A lost animal and a found one can share the photo. The same words with another type, or an adoption, is a contradiction.
            odd = ["type"] if same_text or pair not in RELATED_TYPES else []
            conflicts = [*conflicts, *odd, *(["status"] if "status" in contradictions(new, other, rules) else [])]
            return match(Result.RELATED, Band.WEAK if conflicts else Band.STRONG, max(score or 0, 0.9 if hard else 0.7))
        lost = new if new.type == "LOST" else other if other.type == "LOST" else None
        seen = other if lost is new else new
        too_early = lost is not None and (lost.happened_at - seen.happened_at).total_seconds() > 2 * 86400
        if pair not in RELATED_TYPES or set(conflicts) - {"date"} or score is None or days > rules.related_days or too_early \
                or (km is not None and km > rules.near_km) or score < rules.related:
            return None
        return match(Result.RELATED, Band.STRONG if score >= rules.strong else Band.WEAK, score)

    if hard:
        conflicts = contradictions(new, other, rules)
        supported = _same_place(new, other, km, rules) or (same_text and image is not None)  # one piece of evidence alone is not enough
        certain = not conflicts and None not in pair and supported
        return match(Result.EXACT_DUPLICATE if certain else Result.PROBABLE_DUPLICATE, Band.STRONG, 1.0 if certain else 0.9)
    if image:
        return match(Result.PROBABLE_DUPLICATE, Band.WEAK if conflicts else Band.STRONG, max(score or 0, 0.8))
    if score is None or {"species", "distance", "date"} & set(conflicts) or len(conflicts) > 1 or score < rules.weak:
        return None
    strong = score >= rules.strong and not conflicts and None not in pair and other.active
    return match(Result.PROBABLE_DUPLICATE, Band.STRONG if strong else Band.WEAK, score)


ORDER = {(Result.EXACT_DUPLICATE, Band.STRONG): 0, (Result.PROBABLE_DUPLICATE, Band.STRONG): 1, (Result.PROBABLE_DUPLICATE, Band.WEAK): 2,
         (Result.RELATED, Band.STRONG): 3, (Result.RELATED, Band.WEAK): 4}


@dataclass(frozen=True)
class Verdict:
    result: Result
    matches: tuple[Match, ...]
    canonical: tuple[Kind, object] | None  # only for a confirmed duplicate


def _root(item: Item) -> tuple[Kind, object]:
    return item.canonical or (item.kind, item.ref_id)


def confirm_root(match: Match, new: Item, root: Item | None, rules: Rules) -> Match:
    """A post can repeat another one that was added to a report. The report itself must agree too: it can be closed since then."""
    against = contradictions(new, root, rules) if root else ["status"]
    if match.result is not Result.EXACT_DUPLICATE or not against:
        return match
    return replace(match, result=Result.PROBABLE_DUPLICATE, score=0.9, conflicts=tuple(against))


def decide(matches: list[Match]) -> Verdict:
    ordered = sorted(matches, key=lambda match: (ORDER[match.result, match.band], -match.score, match.other.kind != Kind.NATIVE,
                                                 match.other.happened_at, str(match.other.ref_id)))
    if not ordered:
        return Verdict(Result.NEW, (), None)
    exact = [match for match in ordered if match.result is Result.EXACT_DUPLICATE]
    roots = {_root(match.other) for match in exact}
    natives = {root for root in roots if root[0] is Kind.NATIVE}
    ended = any("status" in match.conflicts and (match.signals["sameText"] or match.signals["image"]) for match in ordered)
    if exact and (len(natives) > 1 or ended):  # two reports of HuellaMap, or the same evidence in a case that ended: a person decides
        return Verdict(Result.PROBABLE_DUPLICATE, tuple(ordered), None)
    if exact:
        return Verdict(Result.EXACT_DUPLICATE, tuple(ordered), next(iter(natives), None) or _root(exact[0].other))
    return Verdict(ordered[0].result, tuple(ordered), None)
