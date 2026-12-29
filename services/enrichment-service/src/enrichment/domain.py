"""Enriched record. Every field says where its value comes from and how sure it is."""
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Generic, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

T = TypeVar("T")


class Source(StrEnum):
    SOURCE = "SOURCE"  # stated by the message of the Scraper, without interpretation
    AI = "AI"
    NONE = "NONE"  # nobody knows it


class ReportType(StrEnum):
    LOST = "LOST"
    FOUND = "FOUND"
    SIGHTED = "SIGHTED"
    ADOPTION = "ADOPTION"


class Species(StrEnum):
    DOG = "DOG"
    CAT = "CAT"
    OTHER = "OTHER"


class Sex(StrEnum):
    MALE = "MALE"
    FEMALE = "FEMALE"


class Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Attributed(Frozen, Generic[T]):
    value: T | None
    source: Source
    confidence: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]

    @model_validator(mode="after")
    def unknown_is_explicit(self):
        if (self.value is None) != (self.source is Source.NONE) or (self.value is None and self.confidence != 0):
            raise ValueError("an unknown value has the source NONE and confidence 0, and only it")
        return self

    @classmethod
    def unknown(cls):
        return cls(value=None, source=Source.NONE, confidence=0)


ShortText = Annotated[str, Field(min_length=1, max_length=80)]
Colors = Annotated[tuple[Annotated[str, Field(min_length=1, max_length=32)], ...], Field(min_length=1, max_length=5)]
Location = Annotated[str, Field(min_length=1, max_length=100)]


class Animal(Frozen):
    type: Attributed[ReportType]
    species: Attributed[Species]
    sex: Attributed[Sex]
    size: Attributed[ShortText]
    colors: Attributed[Colors]
    ageRange: Attributed[ShortText]
    location: Attributed[Location]


class EnrichedPost(Frozen):
    """What is stored. It has no text of the post, only the link."""
    postId: UUID
    correlationId: UUID
    sourceName: str
    sourceUrl: Attributed[str]
    postedAt: Attributed[datetime]
    relevant: bool
    animal: Animal | None
    models: tuple[str, ...]
    enrichedAt: datetime

    @model_validator(mode="after")
    def only_relevant_posts_have_an_animal(self):
        if self.relevant != (self.animal is not None):
            raise ValueError("only a relevant post has an animal")
        return self
