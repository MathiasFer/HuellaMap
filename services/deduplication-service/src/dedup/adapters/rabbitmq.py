"""RabbitMQ. HM-53 owns the topology: every name is configuration and nothing is declared here."""
import json
import logging

import pika
from pika.exceptions import AMQPError

from ..ports import TransientFailure
from ..worker import DeadLetter, Done, Retry

log = logging.getLogger(__name__)
Route = tuple[str, str]  # exchange and routing key


def _open(url: str):
    parameters = pika.URLParameters(url)
    parameters.heartbeat = 300
    parameters.socket_timeout = parameters.blocked_connection_timeout = 10
    connection = pika.BlockingConnection(parameters)
    channel = connection.channel()
    channel.confirm_delivery()
    return connection, channel


def _send(channel, route: Route, body: bytes, properties) -> None:
    channel.basic_publish(route[0], route[1], body, properties, mandatory=True)


class RabbitPublisher:
    """Opens the connection for each group of events, because the other work can be silent for hours."""

    def __init__(self, url: str, route: Route):
        self._url, self._route, self._connection, self._channel = url, route, None, None

    def publish(self, event: dict) -> None:
        try:
            if self._channel is None:
                self._connection, self._channel = _open(self._url)
            _send(self._channel, self._route, json.dumps(event, ensure_ascii=False).encode(), pika.BasicProperties(
                content_type="application/json", delivery_mode=2, message_id=event["eventId"], type=event["eventType"],
                correlation_id=event["payload"]["correlationId"], headers={"idempotency-key": event["aggregateId"]}))
        except (AMQPError, OSError) as error:
            self.close()
            raise TransientFailure(f"broker_{type(error).__name__}") from None

    def close(self) -> None:
        connection, self._connection, self._channel = self._connection, None, None
        if connection is not None and connection.is_open:
            connection.close()


class RabbitWorker:
    def __init__(self, url: str, queue: str, retry: Route, dead_letter: Route):
        self._queue, self._retry, self._dead_letter = queue, retry, dead_letter
        self._connection, self._channel = _open(url)
        self._channel.basic_qos(prefetch_count=1)

    def run(self, handler, idle: float | None = None) -> None:
        for method, properties, body in self._channel.consume(self._queue, inactivity_timeout=idle):
            if method is None:
                break
            attempt = (properties.headers or {}).get("x-attempt", 1)
            attempt = attempt if isinstance(attempt, int) and attempt > 0 else 1
            outcome = handler.handle(body, attempt)
            headers = {name: value for name, value in (properties.headers or {}).items() if not name.startswith("x-")}  # those are of the broker
            headers |= {"x-attempt": attempt, "x-failure-reason": getattr(outcome, "reason", "")[:200]}
            # The identity stays: a reviewed dead letter is replayed by its message id and idempotency key.
            identity = {"message_id": properties.message_id, "correlation_id": properties.correlation_id, "type": properties.type}
            match outcome:
                case Retry(_, delay):
                    _send(self._channel, self._retry, body, pika.BasicProperties(
                        content_type="application/json", delivery_mode=2, headers=headers | {"x-attempt": attempt + 1}, **identity,
                        expiration=str(int(delay * 1000))))
                case DeadLetter():
                    _send(self._channel, self._dead_letter, body, pika.BasicProperties(
                        content_type="application/json", delivery_mode=2, headers=headers, **identity))
                case Done():
                    pass
            self._channel.basic_ack(method.delivery_tag)  # last: a crash repeats the message, and the post id makes that harmless
            log.info("Post message, attempt %d: %s", attempt, getattr(outcome, "result", None) or headers["x-failure-reason"])
        self._channel.cancel()

    def stop(self) -> None:
        self._connection.add_callback_threadsafe(self._channel.cancel)

    def close(self) -> None:
        if self._connection.is_open:
            self._connection.close()
