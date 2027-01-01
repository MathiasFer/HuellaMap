"""Validates the answers of the models and keeps only what the post supports."""
import hashlib
import re
import unicodedata
from typing import Annotated, Generic, TypeVar

from pydantic import Field, StrictBool, ValidationError

from .domain import (Animal, Attributed, Colors, Description, Evidence, EvidenceKind, Frozen, Location, Relevance, ReportType, Sex,
                     ShortText, Source, Species, Status)
from .ports import TransientFailure
from .privacy import has_contact_data

T = TypeVar("T")
PLACEHOLDER = re.compile(r"\[[A-ZÁÉÍÓÚÑ]+_ELIMINAD[OA]\]")
REVIEW_BELOW = 0.7
Confidence = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class Quoted(Frozen, Generic[T]):
    """A value of the text model, with the words of the post that support it."""
    value: T
    confidence: Confidence
    # A real model quotes only an emoji sometimes. _says refuses it, and the rest of the answer is still good.
    evidence: Annotated[str, Field(max_length=300)]


class Seen(Frozen, Generic[T]):
    value: T
    confidence: Confidence


class TextAnswer(Frozen):
    relevant: StrictBool
    relevanceConfidence: Confidence
    type: Quoted[ReportType] | None
    species: Quoted[Species] | None
    sex: Quoted[Sex] | None
    size: Quoted[ShortText] | None
    colors: Quoted[Colors] | None
    ageRange: Quoted[ShortText] | None
    location: Quoted[Location] | None
    description: Quoted[Description] | None


class ImageAnswer(Frozen):
    """Only what a photo can show. Sex, age and place are never taken from it, as in the analysis of Reports."""
    animalPresent: StrictBool
    species: Seen[Species] | None
    size: Seen[ShortText] | None
    colors: Seen[Colors] | None


def _validated(model, raw: str):
    try:
        answer = model.model_validate_json(raw)
    except ValidationError:
        raise TransientFailure("invalid_model_output") from None
    values = [getattr(field, "value", None) for _, field in answer]
    if any(has_contact_data(text) for value in values if value is not None
           for text in (value if isinstance(value, tuple) else (value,))):
        raise TransientFailure("contact_data_in_model_output")
    return answer


def read_text_answer(raw: str) -> TextAnswer:
    return _validated(TextAnswer, raw)


def read_image_answer(raw: str) -> ImageAnswer:
    return _validated(ImageAnswer, raw)


def _plain(text: str) -> str:
    text = "".join(char for char in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(char))
    return " ".join(re.findall(r"\w+", text))


def text_hash(text: str) -> str | None:
    """Finds the same text in another post, whatever its accents, case, signs or hidden data. A short text proves nothing."""
    plain = _plain(PLACEHOLDER.sub(" ", text))
    return hashlib.sha256(plain.encode()).hexdigest() if len(plain) >= 40 else None


def _says(post: str, quote: str) -> bool:
    quote = _plain(quote)
    return len(quote) > 1 and f" {quote} " in f" {_plain(post)} "


def _quoted(field: Quoted | None, post: str) -> Attributed:
    if field is None or not _says(post, field.evidence):
        return Attributed.unknown()
    return Attributed(value=field.value, source=Source.AI, confidence=field.confidence,
                      evidence=Evidence(kind=EvidenceKind.TEXT, quote=field.evidence))


def _seen(field: Seen | None) -> Attributed:
    if field is None:
        return Attributed.unknown()
    return Attributed(value=field.value, source=Source.AI, confidence=field.confidence, evidence=Evidence(kind=EvidenceKind.IMAGE))


def _invents(description: str, post: str) -> bool:
    """A number or a proper name that the post does not have. The first word of a sentence is not a name."""
    known = set(_plain(post).split())
    names = re.findall(r"(?<![.!?] )(?<!^)\b[A-ZÁÉÍÓÚÑ]\w+", description)
    numbers = re.findall(r"\d+", description)
    return bool(PLACEHOLDER.search(description)) or any(_plain(word) not in known for word in names + numbers)


def combine(post: str, text: TextAnswer | None, image: ImageAnswer | None) -> tuple[Animal, list[str]]:
    """The text wins, because its author knows the animal. The photo only fills what the text does not say."""
    seen = image if image is not None and image.animalPresent else None
    said = {name: _quoted(getattr(text, name), post) if text else Attributed.unknown() for name in Animal.model_fields}
    # A place is a fact: it must be in the post with its own words, not only be supported by other words.
    if said["location"].value is not None and not _says(post, said["location"].value):
        said["location"] = Attributed.unknown()
    if said["description"].value is not None and _invents(said["description"].value, post):
        said["description"] = Attributed.unknown()
    shown = {name: _seen(getattr(seen, name)) if seen else Attributed.unknown() for name in ("species", "size", "colors")}
    conflict = None not in (said["species"].value, shown["species"].value) and said["species"].value != shown["species"].value
    result = {name: field if field.value is not None or name not in shown else shown[name] for name, field in said.items()}
    if conflict:
        # Nobody knows which one is right, or whether the photo shows the animal of the post.
        result.update(species=Attributed.unknown(), size=said["size"], colors=said["colors"])
    return Animal.model_validate({name: field.model_dump() for name, field in result.items()}), ["species_conflict"] if conflict else []


def relevance(text: TextAnswer | None, image: ImageAnswer | None) -> Relevance:
    if text is not None:
        return Relevance(relevant=text.relevant, confidence=text.relevanceConfidence)
    if image is not None and image.animalPresent:
        return Relevance(relevant=True, confidence=image.species.confidence if image.species else 0)
    return Relevance(relevant=False, confidence=0)  # a photo without a visible animal does not prove that the post is irrelevant


def classify(judged: Relevance, animal: Animal, doubts: list[str], truncated: bool) -> tuple[Status, tuple[str, ...]]:
    """Only a clear answer rejects a post. Every doubt goes to a person."""
    if not judged.relevant and judged.confidence >= REVIEW_BELOW:
        return Status.IRRELEVANT, ()
    reasons = list(doubts)
    if not judged.relevant or judged.confidence < REVIEW_BELOW:
        reasons.append("uncertain_relevance")
    for name in ("type", "species"):
        field = getattr(animal, name)
        if field.value is None:
            reasons.append(f"unknown_{name}")
        elif field.confidence < REVIEW_BELOW:
            reasons.append(f"uncertain_{name}")
    if truncated:
        reasons.append("text_truncated")
    return (Status.NEEDS_REVIEW, tuple(reasons)) if reasons else (Status.READY, ())
