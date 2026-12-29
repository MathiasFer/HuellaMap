"""Sends the events to RabbitMQ. HM-53 owns the exchange and its routing: this code never declares or names them."""
import json

import pika
from pika.exceptions import AMQPError


class RabbitPublisher:
    def __init__(self, url: str, exchange: str, routing_key: str):
        self._url, self._exchange, self._routing_key = url, exchange, routing_key
        self._connection = self._channel = None

    def _open(self):
        if self._channel is None or not self._channel.is_open:
            self.close()
            parameters = pika.URLParameters(self._url)
            parameters.socket_timeout = parameters.blocked_connection_timeout = 10
            self._connection = pika.BlockingConnection(parameters)
            self._channel = self._connection.channel()
            self._channel.confirm_delivery()
        return self._channel

    def publish(self, event: dict) -> None:
        """Raises when no queue received the event (mandatory) or the broker did not confirm it."""
        properties = pika.BasicProperties(
            content_type="application/json", delivery_mode=2, message_id=event["eventId"], type=event["eventType"],
            correlation_id=event["payload"]["correlationId"], headers={"idempotency-key": event["aggregateId"]})
        try:
            self._open().basic_publish(self._exchange, self._routing_key, json.dumps(event, ensure_ascii=False).encode(),
                                       properties, mandatory=True)
        except AMQPError:
            self.close()
            raise

    def close(self) -> None:
        connection, self._connection, self._channel = self._connection, None, None
        if connection is not None and connection.is_open:
            connection.close()
