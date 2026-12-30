"""Follows the reports of HuellaMap in the topic that Search and Analytics already read, with its own consumer group. It never writes
to Kafka. The first run reads the topic from the beginning; the snapshots of the Reports backfill complete what Kafka no longer has."""
import logging
import time

from confluent_kafka import Consumer, KafkaException, TopicPartition

from .. import contracts
from ..ports import PermanentFailure, TransientFailure
from ..worker import publish_pending

log = logging.getLogger(__name__)


class ReportFollower:
    def __init__(self, config: dict, topic: str, open_service, publisher, max_wait: float = 30):
        self._consumer = Consumer({"auto.offset.reset": "earliest", "enable.auto.commit": False, "allow.auto.create.topics": False, **config})
        self._topic, self._open, self._publisher, self._max_wait, self._running = topic, open_service, publisher, max_wait, True
        self._consumer.subscribe([topic])

    def run(self, until_idle: float | None = None) -> None:
        failures, quiet_since = 0, time.monotonic()
        while self._running:
            message = self._consumer.poll(1.0)
            if message is None:
                if not self._consumer.assignment():  # joining the group is not silence
                    quiet_since = time.monotonic()
                elif until_idle is not None and time.monotonic() - quiet_since > until_idle:
                    return
                continue
            quiet_since = time.monotonic()
            if message.error():
                raise KafkaException(message.error())
            try:
                self._process(message)
                failures = 0
            except TransientFailure as failure:
                # The order matters, so the same event is read again instead of passing to the next one.
                failures += 1
                log.warning("Report event postponed: %s", failure)
                self._consumer.seek(TopicPartition(message.topic(), message.partition(), message.offset()))
                time.sleep(min(2 ** failures, self._max_wait))

    def _process(self, message) -> None:
        with self._open() as service:
            try:
                change = contracts.native(message.value() or b"")
                if change is not None:
                    service.synchronize(change)
            except PermanentFailure as failure:
                service.index.reject_event(message.topic(), message.partition(), message.offset(), str(failure))
                log.error("Report event rejected: %s", failure)
            publish_pending(service.index, self._publisher)
        self._consumer.commit(message, asynchronous=False)

    def stop(self) -> None:
        self._running = False

    def close(self) -> None:
        self._consumer.close()
