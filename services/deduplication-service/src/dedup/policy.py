"""What Reports could do with a post. Reports decides; this is a recommendation, and automatic actions are disabled by default."""
from dataclasses import dataclass
from enum import StrEnum

from .domain import Result
from .matching import Verdict


class Action(StrEnum):
    PUBLISH = "PUBLISH"
    ADD_SOURCE = "ADD_SOURCE"  # to the report or post that it repeats
    REVIEW = "REVIEW"


@dataclass(frozen=True)
class Policy:
    enabled: bool = False
    version: str = "1"
    confidence: float = 0.85  # of the type and the species
    relevance: float = 0.9


@dataclass(frozen=True)
class Recommendation:
    action: Action
    eligible: Action  # what it would be with the policy enabled, to compare during the trial period
    reasons: tuple[str, ...]


def recommend(verdict: Verdict, enriched: dict, located: bool, images_checked: bool, policy: Policy) -> Recommendation:
    reasons = [] if verdict.result is Result.EXACT_DUPLICATE else [f"enrichment_{reason}" for reason in enriched["reviewReasons"]]
    if verdict.result is Result.PROBABLE_DUPLICATE:
        reasons.append("suspected_duplicate")
    if not images_checked:
        reasons.append("image_not_compared")
    if verdict.result in (Result.NEW, Result.RELATED):
        animal = enriched["animal"]
        if min(animal["type"]["confidence"], animal["species"]["confidence"]) < policy.confidence:
            reasons.append("low_confidence")
        if not enriched["relevance"]["relevant"] or enriched["relevance"]["confidence"] < policy.relevance:
            reasons.append("low_relevance")
        if not located:
            reasons.append("unknown_location")
        if animal["description"]["value"] is None:
            reasons.append("unknown_description")
    eligible = Action.REVIEW if reasons else Action.ADD_SOURCE if verdict.result is Result.EXACT_DUPLICATE else Action.PUBLISH
    if policy.enabled:
        return Recommendation(eligible, eligible, tuple(reasons))
    return Recommendation(Action.REVIEW, eligible, (*reasons, "policy_disabled"))
