"""Processes one message. It does not know RabbitMQ: it returns what the consumer must do with the message."""
import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta

from .contract import InvalidMessage, PostImage, RawPost, parse
from .domain import Attributed, EnrichedPost, Source
from .extraction import combine, read_image_answer, read_text_answer
from .ports import (Clock, ImageStore, ModelProvider, PermanentFailure, PostStore, ReportsDelivery, TransientFailure,
                    UsageCounter)


@dataclass(frozen=True)
class Done:
    result: str  # delivered, duplicate or not_relevant


@dataclass(frozen=True)
class Retry:
    reason: str
    delay: float
    counts: bool = True  # False when the wait is not a failure of this message


@dataclass(frozen=True)
class DeadLetter:
    reason: str


Outcome = Done | Retry | DeadLetter


@dataclass(frozen=True)
class Limits:
    max_attempts: int = 5
    first_delay: float = 10
    max_delay: float = 900
    timeout: float = 20
    daily_calls: int = 200


class DailyLimitReached(Exception):
    pass


class EnrichPost:
    def __init__(self, provider: ModelProvider, images: ImageStore, posts: PostStore, reports: ReportsDelivery,
                 usage: UsageCounter, clock: Clock, limits: Limits = Limits()):
        self.provider, self.images, self.posts, self.reports = provider, images, posts, reports
        self.usage, self.clock, self.limits = usage, clock, limits

    def handle(self, body: bytes, attempt: int = 1) -> Outcome:
        """The attempt begins at 1 and only grows with retries that count."""
        try:
            return self._process(parse(body))
        except (InvalidMessage, PermanentFailure) as failure:
            return DeadLetter(str(failure))
        except DailyLimitReached:
            now = self.clock.now().astimezone(UTC)
            tomorrow = datetime.combine(now.date() + timedelta(days=1), time(), UTC)
            return Retry("daily_limit", (tomorrow - now).total_seconds(), counts=False)
        except TransientFailure as failure:
            if attempt >= self.limits.max_attempts:
                return DeadLetter(f"{failure} after {attempt} attempts")
            delay = max(self.limits.first_delay * 2 ** (attempt - 1), failure.retry_after or 0)
            return Retry(str(failure), min(delay, self.limits.max_delay))

    def _process(self, raw: RawPost) -> Done:
        post = self.posts.get(raw.postId)
        if post is not None and (not post.relevant or self.posts.is_delivered(raw.postId)):
            return Done("duplicate")
        # Stored before the delivery, so a failed delivery does not pay for the models again.
        post = post or self.posts.add(self._enrich(raw))
        if not post.relevant:
            return Done("not_relevant")
        # A crash before the mark delivers again with the same key. Reports must answer with the same report.
        self.posts.mark_delivered(post.postId, self.reports.deliver(post, str(post.postId)))
        return Done("delivered")

    def _enrich(self, raw: RawPost) -> EnrichedPost:
        images = [(image.contentType, self._image(image)) for image in raw.images]
        text = image = None
        if raw.text.strip():
            self._count_call()
            text = read_text_answer(self.provider.read_text(raw.text, self.limits.timeout))
        if images and (text is None or text.relevant):
            self._count_call()
            image = read_image_answer(self.provider.look_at(images, self.limits.timeout))
        animal = combine(raw.text, text, image)
        return EnrichedPost(
            postId=raw.postId, correlationId=raw.correlationId, sourceName=raw.source,
            sourceUrl=Attributed(value=raw.sourceUrl, source=Source.SOURCE, confidence=1),
            postedAt=Attributed(value=raw.postedAt, source=Source.SOURCE, confidence=1) if raw.postedAt else Attributed.unknown(),
            relevant=animal is not None, animal=animal, models=(self.provider.name,), enrichedAt=self.clock.now())

    def _image(self, image: PostImage) -> bytes:
        content = self.images.read(image.objectKey)
        if len(content) != image.sizeBytes or hashlib.sha256(content).hexdigest() != image.sha256:
            raise PermanentFailure("image_differs_from_message")
        return content

    def _count_call(self):
        if not self.usage.take(self.clock.now().astimezone(UTC).date(), self.limits.daily_calls):
            raise DailyLimitReached
