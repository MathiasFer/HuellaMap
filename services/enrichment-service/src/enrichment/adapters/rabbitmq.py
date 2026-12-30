"""RabbitMQ. HM-53 owns the topology: every name is configuration and nothing is declared here.

It expects two waiting queues that return the messages to the work queue when their time ends. They are separate because RabbitMQ
only checks the first message of a queue, so a wait of hours would hold the retries of seconds behind it.
"""
import json
from dataclasses import dataclass

import pika

from ..consumer import Message, consume


@dataclass(frozen=True)
class Routes:
    """An exchange and a routing key for each destination, written `exchange:key`."""
    queue: str
    retry: tuple[str, str]
    wait: tuple[str, str]
    dead_letter: tuple[str, str]
    enriched: tuple[str, str]


class RabbitBroker:
    def __init__(self, url: str, routes: Routes):
        parameters = pika.URLParameters(url)
        parameters.heartbeat = 300  # longer than the calls to the models
        parameters.socket_timeout = parameters.blocked_connection_timeout = 10
        self._routes = routes
        self._connection = pika.BlockingConnection(parameters)
        self._channel = self._connection.channel()
        self._channel.confirm_delivery()
        self._channel.basic_qos(prefetch_count=1)

    def _send(self, route, body: bytes, properties) -> None:
        self._channel.basic_publish(route[0], route[1], body, properties, mandatory=True)

    @staticmethod
    def _properties(message, attempt: int, reason: str, **options):
        """The identity stays: a reviewed dead letter is replayed by its message id and idempotency key."""
        old = message.properties or pika.BasicProperties()
        headers = {name: value for name, value in (old.headers or {}).items() if not name.startswith("x-")}  # those are of the broker
        headers |= {"x-attempt": attempt, "x-failure-reason": reason[:200]}
        return pika.BasicProperties(content_type="application/json", delivery_mode=2, message_id=old.message_id, type=old.type,
                                    correlation_id=old.correlation_id, headers=headers, **options)

    def acknowledge(self, message):
        self._channel.basic_ack(message.tag)

    def retry(self, message, delay, next_attempt, reason, long_wait):
        properties = self._properties(message, next_attempt, reason, expiration=str(int(delay * 1000)))
        self._send(self._routes.wait if long_wait else self._routes.retry, message.body, properties)
        self.acknowledge(message)  # a crash before this repeats the message, and the post id makes that harmless

    def dead_letter(self, message, reason):
        self._send(self._routes.dead_letter, message.body, self._properties(message, message.attempt, reason))
        self.acknowledge(message)

    def publish(self, event):
        self._send(self._routes.enriched, json.dumps(event, ensure_ascii=False).encode(), pika.BasicProperties(
            content_type="application/json", delivery_mode=2, message_id=event["eventId"], type=event["eventType"],
            correlation_id=event["payload"]["correlationId"], headers={"idempotency-key": event["aggregateId"]}))

    def run(self, handler, idle: float | None = None) -> None:
        """Until `stop`, or until nothing arrives in `idle` seconds."""
        for method, properties, body in self._channel.consume(self._routes.queue, inactivity_timeout=idle):
            if method is None:
                break
            attempt = (properties.headers or {}).get("x-attempt", 1)
            consume(handler, self, Message(body, attempt if isinstance(attempt, int) and attempt > 0 else 1, method.delivery_tag, properties))
        self._channel.cancel()

    def stop(self) -> None:
        self._connection.add_callback_threadsafe(self._channel.cancel)

    def close(self) -> None:
        if self._connection.is_open:
            self._connection.close()
