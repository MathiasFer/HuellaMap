"""Replay a reviewed DLQ head. The source is acknowledged only after a confirmed publish."""
import argparse
import copy
import os
from urllib.parse import urlsplit

from topology import STAGES, definitions


def replay_one(channel, namespace, stage, message_id):
    definitions(namespace, "/")  # Validate the namespace before selecting a queue.
    method, properties, body = channel.basic_get(f"{namespace}.{stage}.dlq", auto_ack=False)
    if method is None:
        return False
    try:
        headers = properties.headers or {}
        if properties.message_id != message_id or not headers.get("idempotency-key"):
            raise ValueError("The head is not the reviewed message with a valid idempotency key")
        outgoing = copy.copy(properties)
        broker_headers = {"x-attempt", "x-failure-reason", "x-death", "x-delivery-count"}
        outgoing.headers = {key: value for key, value in headers.items()
                            if key not in broker_headers and not key.startswith(("x-first-death-", "x-last-death-"))}
        outgoing.expiration = None
        outgoing.delivery_mode = 2
        channel.confirm_delivery()
        channel.basic_publish(f"{namespace}.work", STAGES[stage], body, outgoing, mandatory=True)
    except Exception:
        if channel.is_open:
            channel.basic_nack(method.delivery_tag, requeue=True)
        raise
    channel.basic_ack(method.delivery_tag)
    return True


def main():
    import pika

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--namespace", default="local")
    parser.add_argument("--stage", required=True, choices=STAGES)
    parser.add_argument("--message-id", required=True)
    args = parser.parse_args()
    try:
        address = os.environ["AMQP_URL"]
        destination = urlsplit(address)
        if destination.scheme != "amqps" and (
                args.namespace != "local" or destination.hostname not in {"localhost", "127.0.0.1", "::1"}):
            raise ValueError("Verified TLS is required off loopback")
        if destination.scheme == "amqps":
            import ssl

            context = ssl.create_default_context(cafile=os.environ.get("AMQP_CA_FILE"))
            parameters = pika.URLParameters(address)
            parameters.ssl_options = pika.SSLOptions(context, parameters.host)
        else:
            parameters = pika.URLParameters(address)
        parameters.connection_attempts = 1
        parameters.socket_timeout = parameters.blocked_connection_timeout = 10
        with pika.BlockingConnection(parameters) as connection:
            if not replay_one(connection.channel(), args.namespace, args.stage, args.message_id):
                raise ValueError("Queue is empty")
    except (KeyError, ValueError, OSError, pika.exceptions.AMQPError):
        parser.exit(1, "Replay did not complete. Check the reviewed head and broker state before retrying.\n")
    print("Replay confirmed")


if __name__ == "__main__":
    main()
