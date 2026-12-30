"""What is compared. It does not know databases, brokers or models."""
import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from math import asin, cos, radians, sin, sqrt
from uuid import UUID


class Kind(StrEnum):
    NATIVE = "NATIVE"  # a report of HuellaMap
    EXTERNAL = "EXTERNAL"  # an imported post


class Result(StrEnum):
    EXACT_DUPLICATE = "EXACT_DUPLICATE"
    PROBABLE_DUPLICATE = "PROBABLE_DUPLICATE"
    RELATED = "RELATED"
    NEW = "NEW"


class Band(StrEnum):
    STRONG = "STRONG"
    WEAK = "WEAK"


@dataclass(frozen=True)
class ImageHash:
    sha256: str
    phash: int | None  # None: too flat to compare by its look
    dhash: int | None


@dataclass(frozen=True)
class SourceReference:
    platform: str
    type: str
    url: str
    name: str | None
    published_at: datetime


@dataclass(frozen=True)
class Item:
    kind: Kind
    ref_id: UUID
    type: str | None
    species: str | None
    sex: str | None
    size: str | None
    colors: frozenset[str]
    happened_at: datetime
    place: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    text: str = ""  # what the embedding is made of
    text_hash: str | None = None
    images: tuple[ImageHash, ...] = ()
    active: bool = True
    canonical: tuple[Kind, UUID] | None = None
    sources: tuple[SourceReference, ...] = field(default=(), compare=False)


PLACEHOLDER = re.compile(r"\[[A-ZÁÉÍÓÚÑ]+_ELIMINAD[OA]\]")


def plain(text: str) -> str:
    text = "".join(char for char in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(char))
    return " ".join(re.findall(r"\w+", text))


def text_hash(text: str) -> str | None:
    """The rule of `textHash` in contracts/events/enrichment, for the native reports."""
    words = plain(PLACEHOLDER.sub(" ", text))
    return hashlib.sha256(words.encode()).hexdigest() if len(words) >= 40 else None


_COLORS = {"marron": "cafe", "brown": "cafe", "chocolate": "cafe", "canela": "beige", "miel": "beige", "crema": "beige", "dorado": "beige",
           "amarillo": "beige", "golden": "beige", "plomo": "gris", "gray": "gris", "grey": "gris", "ceniza": "gris", "black": "negro",
           "white": "blanco", "orange": "naranja", "anaranjado": "naranja", "tomate": "naranja"}
_SIZES = {"pequeno": 1, "chico": 1, "mini": 1, "small": 1, "mediano": 2, "medium": 2, "grande": 3, "large": 3, "gigante": 3}


def _word(word: str) -> str:
    word = plain(word).split(" ")[0] if word else ""
    word = word[:-1] if len(word) > 3 and word.endswith("s") else word
    return word[:-1] + "o" if len(word) > 3 and word.endswith("a") else word


def colors(values) -> frozenset[str]:
    """The same color with one name. Some names end in "a" (naranja, canela), so they are searched before the masculine form."""
    found = set()
    for value in values or ():
        for part in re.split(r"[,/]| y | con ", value):
            first = (plain(part).split() or [""])[0]
            name = _COLORS.get(first) or (first if first in _COLORS.values() else _COLORS.get(_word(first), _word(first)))
            if name:
                found.add(name)
    return frozenset(found)


def size(value: str | None) -> str | None:
    level = _SIZES.get(_word(value)) if value else None
    return str(level) if level else None


def kilometers(one: Item, other: Item) -> float | None:
    if None in (one.latitude, one.longitude, other.latitude, other.longitude):
        return None
    a, b, c, d = map(radians, (one.latitude, one.longitude, other.latitude, other.longitude))
    return 12742 * asin(sqrt(sin((c - a) / 2) ** 2 + cos(a) * cos(c) * sin((d - b) / 2) ** 2))
