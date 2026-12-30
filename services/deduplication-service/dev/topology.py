"""Queues for this computer and for the integration tests ONLY. The names of the platform are a decision of HM-53 (#191)."""
import os

import pika


def declare(channel, prefix: str = "local-dedup") -> None:
    channel.exchange_declare(prefix, "direct", durable=True)
    for name in ("work", "retry", "dead", "assessed"):
        back = {"x-dead-letter-exchange": prefix, "x-dead-letter-routing-key": "work"} if name == "retry" else {}
        channel.queue_declare(f"{prefix}.{name}", durable=True, arguments=back)
        channel.queue_bind(f"{prefix}.{name}", prefix, name)


if __name__ == "__main__":
    connection = pika.BlockingConnection(pika.URLParameters(os.environ["RABBITMQ_URL"]))
    declare(connection.channel())
    connection.close()
