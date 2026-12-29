from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from .domain import EnrichedPost


class TransientFailure(Exception):
    """Worth trying again: timeout, 429, 5xx, or an answer that does not validate."""

    def __init__(self, reason: str, retry_after: float | None = None):
        super().__init__(reason)
        self.retry_after = retry_after


class PermanentFailure(Exception):
    """Trying again gives the same result."""


class ModelProvider(Protocol):
    """Returns the raw JSON of the model. The core validates it, so no adapter can skip that."""
    name: str  # changes with the model or the prompt, because it is part of the key of a stored analysis

    def read_text(self, text: str, timeout: float) -> str: ...

    def look_at(self, images: list[tuple[str, bytes]], timeout: float) -> str: ...


class ImageStore(Protocol):
    def read(self, key: str) -> bytes: ...


class PostStore(Protocol):
    def get(self, post_id: UUID) -> EnrichedPost | None: ...

    def add(self, post: EnrichedPost) -> EnrichedPost:
        """Store it unless the post exists. Returns the stored one, atomically."""

    def is_published(self, post_id: UUID) -> bool: ...

    def mark_published(self, post_id: UUID) -> None: ...


class AnalysisStore(Protocol):
    """Valid answers of the models by content. This is exact reuse: similar posts belong to HM-72."""

    def get_analysis(self, key: str) -> str | None: ...

    def put_analysis(self, key: str, answer: str) -> None: ...


class EnrichedPublisher(Protocol):
    def publish(self, event: dict) -> None:
        """Gives the post to the next stage, deduplication. Returns only when the broker has it."""


class UsageCounter(Protocol):
    def take(self, day: date, limit: int) -> bool:
        """Count one call of the model, atomically. False when the day has no calls left."""


class Clock(Protocol):
    def now(self) -> datetime: ...
