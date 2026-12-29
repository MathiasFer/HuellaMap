"""Validates the answers of the models and keeps only what the post supports."""
import re
import unicodedata
from typing import Annotated, Generic, TypeVar

from pydantic import Field, StrictBool, ValidationError

from .domain import Animal, Attributed, Colors, Frozen, Location, ReportType, Sex, ShortText, Source, Species
from .ports import TransientFailure
from .privacy import has_contact_data

T = TypeVar("T")
Confidence = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class Quoted(Frozen, Generic[T]):
    """A value of the text model, with the words of the post that support it."""
    value: T
    confidence: Confidence
    evidence: Annotated[str, Field(min_length=2, max_length=300)]


class Seen(Frozen, Generic[T]):
    value: T
    confidence: Confidence


class TextAnswer(Frozen):
    relevant: StrictBool
    type: Quoted[ReportType] | None
    species: Quoted[Species] | None
    sex: Quoted[Sex] | None
    size: Quoted[ShortText] | None
    colors: Quoted[Colors] | None
    ageRange: Quoted[ShortText] | None
    location: Quoted[Location] | None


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


def _says(post: str, quote: str) -> bool:
    quote = _plain(quote)
    return bool(quote) and f" {quote} " in f" {_plain(post)} "


def _quoted(field: Quoted | None, post: str) -> Attributed:
    if field is None or not _says(post, field.evidence):
        return Attributed.unknown()
    return Attributed(value=field.value, source=Source.AI, confidence=field.confidence)


def _seen(field: Seen | None) -> Attributed:
    return Attributed.unknown() if field is None else Attributed(value=field.value, source=Source.AI, confidence=field.confidence)


def combine(post: str, text: TextAnswer | None, image: ImageAnswer | None) -> Animal | None:
    """The text wins, because its author knows the animal. The photo only fills what the text does not say."""
    if text is not None and not text.relevant:
        return None
    seen = image if image is not None and image.animalPresent else None
    if text is None and seen is None:
        return None
    said = {name: _quoted(getattr(text, name), post) if text else Attributed.unknown() for name in Animal.model_fields}
    # A place is a fact: it must be in the post with its own words, not only be supported by other words.
    if said["location"].value is not None and not _says(post, said["location"].value):
        said["location"] = Attributed.unknown()
    shown = {name: _seen(getattr(seen, name)) if seen else Attributed.unknown() for name in ("species", "size", "colors")}
    conflict = None not in (said["species"].value, shown["species"].value) and said["species"].value != shown["species"].value
    result = {name: field if field.value is not None or name not in shown else shown[name] for name, field in said.items()}
    if conflict:
        # Nobody knows which one is right, or whether the photo shows the animal of the post.
        result.update(species=Attributed.unknown(), size=said["size"], colors=said["colors"])
    return Animal.model_validate({name: field.model_dump() for name, field in result.items()})
