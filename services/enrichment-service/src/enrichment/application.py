"""Processes one message. It does not know RabbitMQ: it returns what the consumer must do with the message."""
import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta

from .contract import InvalidMessage, PostImage, RawPost, parse
from .domain import Attributed, EnrichedPost, Status
from .events import post_enriched
from .extraction import REVIEW_BELOW, classify, combine, read_image_answer, read_text_answer, relevance, text_hash
from .ports import (AnalysisStore, Clock, EnrichedPublisher, ImageStore, ModelProvider, PermanentFailure, PostStore, TransientFailure,
                    UsageCounter)


@dataclass(frozen=True)
class Done:
    result: str  # published, duplicate or irrelevant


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
    def __init__(self, provider: ModelProvider, images: ImageStore, posts: PostStore, analyses: AnalysisStore,
                 publisher: EnrichedPublisher, usage: UsageCounter, clock: Clock, limits: Limits = Limits()):
        self.provider, self.images, self.posts, self.analyses = provider, images, posts, analyses
        self.publisher, self.usage, self.clock, self.limits = publisher, usage, clock, limits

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
        except Exception as error:  # unknown errors are also retried, and never show the content
            failure = error if isinstance(error, TransientFailure) else TransientFailure(f"unexpected_{type(error).__name__}")
            if attempt >= self.limits.max_attempts:
                return DeadLetter(f"{failure} after {attempt} attempts")
            delay = max(self.limits.first_delay * 2 ** (attempt - 1), failure.retry_after or 0)
            return Retry(str(failure), min(delay, self.limits.max_delay))

    def _process(self, raw: RawPost) -> Done:
        post = self.posts.get(raw.postId)
        if post is not None and (post.status is Status.IRRELEVANT or self.posts.is_published(raw.postId)):
            return Done("duplicate")
        # Stored before it is published, so a failure of the broker does not pay for the models again.
        post = post or self.posts.add(self._enrich(raw))
        if post.status is Status.IRRELEVANT:
            return Done("irrelevant")
        # A crash before the mark publishes the same event again, with the same eventId.
        self.publisher.publish(post_enriched(post))
        self.posts.mark_published(post.postId)
        return Done("published")

    def _enrich(self, raw: RawPost) -> EnrichedPost:
        images = [(image.contentType, self._image(image)) for image in raw.images]
        text = image = None
        if raw.text.strip():
            text = self._analyse("text", raw.text, read_text_answer, lambda: self.provider.read_text(raw.text, self.limits.timeout))
        judged = relevance(text, None)
        if images and (text is None or judged.relevant or judged.confidence < REVIEW_BELOW):
            image = self._analyse("image", "".join(item.sha256 for item in raw.images), read_image_answer,
                                  lambda: self.provider.look_at(images, self.limits.timeout))
        judged = relevance(text, image)
        animal, doubts = combine(raw.text, text, image)
        status, reasons = classify(judged, animal, doubts, raw.textTruncated)
        return EnrichedPost(
            postId=raw.postId, correlationId=raw.correlationId, source=raw.source, sourceUrl=Attributed.stated(raw.sourceUrl),
            sharedIn=raw.sharedIn, postedAt=Attributed.stated(raw.postedAt), status=status, reviewReasons=reasons, relevance=judged,
            animal=None if status is Status.IRRELEVANT else animal, images=raw.images, textHash=text_hash(raw.text), models=(self.provider.name,),
            enrichedAt=self.clock.now())

    def _analyse(self, kind: str, content: str, read, ask):
        """The same content with the same model and prompt is paid once."""
        key = hashlib.sha256("\n".join((kind, self.provider.name, " ".join(content.split()))).encode()).hexdigest()
        known = self.analyses.get_analysis(key)
        if known is not None:
            return read(known)
        self._count_call()
        answer = ask()
        result = read(answer)
        self.analyses.put_analysis(key, answer)
        return result

    def _image(self, image: PostImage) -> bytes:
        content = self.images.read(image.objectKey)
        if len(content) != image.sizeBytes or hashlib.sha256(content).hexdigest() != image.sha256:
            raise PermanentFailure("image_differs_from_message")
        return content

    def _count_call(self):
        if not self.usage.take(self.clock.now().astimezone(UTC).date(), self.limits.daily_calls):
            raise DailyLimitReached
