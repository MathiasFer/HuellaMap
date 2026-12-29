"""Input message. `post.collected` v1, provisional until HM-54 approves it: see contracts/events/scraper/README.md."""
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, StrictInt, ValidationError, model_serializer, model_validator

from .privacy import has_contact_data


class InvalidMessage(Exception):
    """The message can never be processed. Its reason never repeats the content."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


Link = Annotated[str, Field(pattern=r"^https://[^\s?#@]+$", max_length=2048)]
Name = Annotated[str, Field(min_length=1, max_length=120)]


class PostImage(Strict):
    objectKey: Annotated[str, Field(pattern=r"^raw-posts/[0-9a-f]{64}\.jpg$")]
    contentType: Literal["image/jpeg"]
    sizeBytes: Annotated[int, Field(ge=1, le=5_242_880)]
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class PostSource(Strict):
    platform: Literal["FACEBOOK"]
    type: Literal["GROUP", "PROFILE"]
    monitored: StrictBool
    name: Name | None = None

    @model_validator(mode="before")
    @classmethod
    def omitted_not_null(cls, data):
        if isinstance(data, dict) and "name" in data and (data["name"] is None or data.get("type") == "PROFILE"):
            raise ValueError("a profile has no name, and an unknown name is omitted")
        return data

    @model_serializer(mode="wrap")
    def omit_unknown_name(self, handler):
        return {name: value for name, value in handler(self).items() if value is not None}


class Share(Strict):
    name: Name
    url: Link
    sharedAt: AwareDatetime


class Sanitizer(Strict):
    version: Annotated[str, Field(min_length=1, max_length=40)]
    redacted: tuple[Literal["PHONE", "EMAIL", "ID_NUMBER", "BANK_ACCOUNT", "OTHER_NUMBER", "LINK", "HANDLE", "PERSON_NAME"], ...]

    @model_validator(mode="after")
    def unique(self):
        if len(set(self.redacted)) != len(self.redacted):
            raise ValueError("repeated kinds")
        return self


class RawPost(Strict):
    schemaVersion: Literal[1]
    postId: UUID
    correlationId: UUID
    source: PostSource
    sourceUrl: Link
    postedAt: AwareDatetime
    collectedAt: AwareDatetime
    sharedIn: Annotated[tuple[Share, ...], Field(max_length=20)]
    text: Annotated[str, Field(max_length=5000)]
    textTruncated: StrictBool
    images: Annotated[tuple[PostImage, ...], Field(max_length=5)]
    imageCount: Annotated[StrictInt, Field(ge=0)]
    sanitizer: Sanitizer

    @model_validator(mode="after")
    def has_content(self):
        if not self.text.strip() and not self.images:
            raise ValueError("a post needs text or images")
        return self


class PostCollected(Strict):
    eventId: UUID
    eventType: Literal["post.collected"]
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
        post = PostCollected.model_validate_json(body).payload
    except ValidationError as error:
        # Only locations and types: the input could contain personal data.
        problems = sorted({f"{'.'.join(map(str, row['loc'][:3])) or 'message'}:{row['type']}" for row in error.errors()
                           if row["type"] != "extra_forbidden"} |
                          {"unexpected_field" for row in error.errors() if row["type"] == "extra_forbidden"})
        raise InvalidMessage("invalid_message " + ",".join(problems)) from None
    if has_contact_data(post.text):
        raise InvalidMessage("contact_data_in_text")
    return post
