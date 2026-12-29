"""Sends the events of the outbox. An event is marked only after the broker confirms it, so it can arrive twice but never get lost."""
import logging
from datetime import timedelta
from typing import Protocol

log = logging.getLogger(__name__)


class EventPublisher(Protocol):
    def publish(self, event: dict) -> None:
        """Returns only when the broker has stored the event."""


class Outbox(Protocol):
    def deliver_next(self, send, retry_delay) -> bool | None:
        """True: sent. False: failed and postponed. None: nothing to send now."""


def retry_delay(attempts: int) -> timedelta:
    return min(timedelta(seconds=30) * 2 ** min(attempts, 10), timedelta(hours=1))


def relay(outbox: Outbox, publisher: EventPublisher, limit: int = 1000) -> tuple[int, int]:
    """Stops after three failures in a row: the broker is down, and the events keep waiting."""
    sent = failed = in_a_row = 0
    while sent + failed < limit and in_a_row < 3:
        result = outbox.deliver_next(publisher.publish, retry_delay)
        if result is None:
            break
        sent, failed, in_a_row = (sent + 1, failed, 0) if result else (sent, failed + 1, in_a_row + 1)
    log.info("Events: %d sent, %d failed", sent, failed)
    return sent, failed
