"""What to do with each message. It knows the outcomes, not RabbitMQ."""
import logging
from dataclasses import dataclass
from typing import Protocol

from .application import DeadLetter, Done, EnrichPost, Retry

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Message:
    body: bytes
    attempt: int
    tag: object
    properties: object = None  # of the broker, to keep the identity of the message when it moves to another queue


class Broker(Protocol):
    """Each method returns only when the broker has the message safe in its new place."""

    def acknowledge(self, message: Message) -> None: ...

    def retry(self, message: Message, delay: float, next_attempt: int, reason: str, long_wait: bool) -> None: ...

    def dead_letter(self, message: Message, reason: str) -> None: ...


def consume(handler: EnrichPost, broker: Broker, message: Message) -> None:
    outcome = handler.handle(message.body, message.attempt)
    match outcome:
        case Done():
            broker.acknowledge(message)
        case Retry(reason, delay, counts):
            broker.retry(message, delay, message.attempt + 1 if counts else message.attempt, reason, long_wait=not counts)
        case DeadLetter(reason):
            broker.dead_letter(message, reason)
    log.info("Message %s, attempt %d: %s", type(outcome).__name__, message.attempt, getattr(outcome, "reason", getattr(outcome, "result", "")))
