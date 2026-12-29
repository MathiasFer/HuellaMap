"""Queues for this computer and for the integration tests ONLY. The names of the platform are a decision of HM-53 (#191)."""
import os
import sys

import pika


def declare(channel, prefix: str = "local") -> dict[str, str]:
    """Returns the environment of the worker."""
    names = {name: f"{prefix}.{name}" for name in ("work", "retry", "wait", "dead", "enriched")}
    channel.exchange_declare(prefix, "direct", durable=True)
    for name, queue in names.items():
        back = {"x-dead-letter-exchange": prefix, "x-dead-letter-routing-key": "work"} if name in ("retry", "wait") else {}
        channel.queue_declare(queue, durable=True, arguments=back)
        channel.queue_bind(queue, prefix, name)
    return {"ENRICHMENT_QUEUE": names["work"], "RETRY_ROUTE": f"{prefix}:retry", "WAIT_ROUTE": f"{prefix}:wait",
            "DEAD_LETTER_ROUTE": f"{prefix}:dead", "ENRICHED_ROUTE": f"{prefix}:enriched"}


if __name__ == "__main__":
    connection = pika.BlockingConnection(pika.URLParameters(os.environ["RABBITMQ_URL"]))
    print(declare(connection.channel()), file=sys.stderr)
    connection.close()
