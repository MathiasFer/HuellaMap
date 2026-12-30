"""What to do with a post message. The broker only follows the outcome."""
import logging
from dataclasses import dataclass

from . import contracts
from .ports import PermanentFailure, TransientFailure

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Done:
    result: str


@dataclass(frozen=True)
class Retry:
    reason: str
    delay: float


@dataclass(frozen=True)
class DeadLetter:
    reason: str


def publish_pending(index, publisher, limit: int = 500) -> int:
    sent = 0
    while sent < limit and index.publish_next(publisher.publish):
        sent += 1
    return sent


class PostHandler:
    def __init__(self, open_service, publisher, max_attempts: int = 5, first_delay: float = 10):
        self.open_service, self.publisher, self.max_attempts, self.first_delay = open_service, publisher, max_attempts, first_delay

    def handle(self, body: bytes, attempt: int = 1):
        try:
            post = contracts.enriched(body)
            with self.open_service() as service:
                new = service.assess(post)
                publish_pending(service.index, self.publisher)
            return Done("assessed" if new else "duplicate_message")
        except PermanentFailure as failure:
            return DeadLetter(str(failure))
        except Exception as error:  # the reason never shows the content
            reason = str(error) if isinstance(error, TransientFailure) else f"unexpected_{type(error).__name__}"
            if attempt >= self.max_attempts:
                return DeadLetter(f"{reason} after {attempt} attempts")
            return Retry(reason, min(self.first_delay * 2 ** (attempt - 1), 900))
