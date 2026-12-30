"""Enriched record. Every field says where its value comes from and how sure it is."""
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Generic, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .contract import PostImage, PostSource, Share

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


class EvidenceKind(StrEnum):
    TEXT = "TEXT"
    IMAGE = "IMAGE"


class Evidence(Frozen):
    kind: EvidenceKind
    quote: Annotated[str, Field(min_length=1, max_length=300)] | None = None  # words of the sanitized post

    @model_validator(mode="after")
    def only_text_has_a_quote(self):
        if (self.kind is EvidenceKind.TEXT) != (self.quote is not None):
            raise ValueError("a text needs a quote and an image has none")
        return self


class Attributed(Frozen, Generic[T]):
    value: T | None
    source: Source
    confidence: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
    evidence: Evidence | None = None

    @model_validator(mode="after")
    def coherent(self):
        if (self.value is None) != (self.source is Source.NONE) or (self.value is None and self.confidence != 0):
            raise ValueError("an unknown value has the source NONE and confidence 0, and only it")
        if (self.source is Source.AI) != (self.evidence is not None):
            raise ValueError("every value of a model has evidence, and only it")
        return self

    @classmethod
    def unknown(cls):
        return cls(value=None, source=Source.NONE, confidence=0)

    @classmethod
    def stated(cls, value):
        return cls(value=value, source=Source.SOURCE, confidence=1)


ShortText = Annotated[str, Field(min_length=1, max_length=80)]
Colors = Annotated[tuple[Annotated[str, Field(min_length=1, max_length=32)], ...], Field(min_length=1, max_length=5)]
Location = Annotated[str, Field(min_length=1, max_length=100)]
Description = Annotated[str, Field(min_length=1, max_length=400)]


class Animal(Frozen):
    type: Attributed[ReportType]
    species: Attributed[Species]
    sex: Attributed[Sex]
    size: Attributed[ShortText]
    colors: Attributed[Colors]
    ageRange: Attributed[ShortText]
    location: Attributed[Location]
    description: Attributed[Description]


class Status(StrEnum):
    READY = "READY"
    NEEDS_REVIEW = "NEEDS_REVIEW"  # something important is unknown or doubtful
    IRRELEVANT = "IRRELEVANT"


class Relevance(Frozen):
    relevant: bool
    confidence: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class EnrichedPost(Frozen):
    """What is stored. It has the quotes that support each value, not the whole text."""
    postId: UUID
    correlationId: UUID
    source: PostSource
    sourceUrl: Attributed[str]
    sharedIn: tuple[Share, ...]
    postedAt: Attributed[datetime]
    status: Status
    reviewReasons: tuple[str, ...]
    relevance: Relevance
    animal: Animal | None
    images: tuple[PostImage, ...]
    textHash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None
    models: tuple[str, ...]
    enrichedAt: datetime

    @model_validator(mode="after")
    def coherent(self):
        if (self.status is Status.IRRELEVANT) != (self.animal is None):
            raise ValueError("only an irrelevant post has no animal")
        if (self.status is Status.NEEDS_REVIEW) != bool(self.reviewReasons):
            raise ValueError("a review needs reasons, and only it")
        return self
