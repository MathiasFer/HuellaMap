"""Input message. Provisional, not agreed with the Scraper yet: see contracts/events/scraper/README.md."""
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator

from .privacy import has_contact_data


class InvalidMessage(Exception):
    """The message can never be processed. Its reason never repeats the content."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PostImage(Strict):
    objectKey: Annotated[str, Field(pattern=r"^raw-posts/[A-Za-z0-9/_.-]+$", max_length=512)]
    contentType: Literal["image/jpeg", "image/png", "image/webp"]
    sizeBytes: Annotated[int, Field(ge=1, le=5_242_880)]
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class RawPost(Strict):
    schemaVersion: Literal[1]
    postId: UUID
    correlationId: UUID
    source: Annotated[str, Field(pattern=r"^[a-z0-9-]{1,40}$")]
    sourceUrl: Annotated[str, Field(pattern=r"^https://[^\s?#@]+$", max_length=2048)]
    postedAt: AwareDatetime | None = None
    text: Annotated[str, Field(max_length=5000)]
    images: Annotated[tuple[PostImage, ...], Field(max_length=5)]
    sanitizerVersion: Annotated[str, Field(min_length=1, max_length=40)]

    @model_validator(mode="before")
    @classmethod
    def omitted_not_null(cls, data):
        if isinstance(data, dict) and "postedAt" in data and data["postedAt"] is None:
            raise ValueError("postedAt must be omitted when unknown")
        return data

    @model_validator(mode="after")
    def has_content(self):
        if not self.text.strip() and not self.images:
            raise ValueError("a post needs text or images")
        return self


class RawPostScraped(Strict):
    eventId: UUID
    eventType: Literal["RawPostScraped"]
    aggregateId: UUID
    occurredAt: AwareDatetime
    payload: RawPost

    @model_validator(mode="after")
    def same_post(self):
        if self.aggregateId != self.payload.postId:
            raise ValueError("aggregateId must be the postId")
        return self


def parse(body: bytes) -> RawPost:
    try:
        post = RawPostScraped.model_validate_json(body).payload
    except ValidationError as error:
        # Only locations and types: the input could contain personal data.
        problems = sorted({f"{'.'.join(map(str, row['loc'][:3])) or 'message'}:{row['type']}" for row in error.errors()
                           if row["type"] != "extra_forbidden"} |
                          {"unexpected_field" for row in error.errors() if row["type"] == "extra_forbidden"})
        raise InvalidMessage("invalid_message " + ",".join(problems)) from None
    if has_contact_data(post.text):
        raise InvalidMessage("contact_data_in_text")
    return post
