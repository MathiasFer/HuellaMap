"""The worker: takes messages from RabbitMQ until it receives a stop signal."""
import logging
import signal
from datetime import UTC, datetime

from . import settings
from .adapters.rabbitmq import RabbitBroker, Routes
from .application import EnrichPost


class SystemClock:
    def now(self):
        return datetime.now(UTC)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for name in ("pika", "httpx"):
        logging.getLogger(name).setLevel(logging.WARNING)
    routes = Routes(settings.required("ENRICHMENT_QUEUE"), *(settings.route(name) for name in (
        "RETRY_ROUTE", "WAIT_ROUTE", "DEAD_LETTER_ROUTE", "ENRICHED_ROUTE")))
    store, provider, images = settings.store(), settings.provider(), settings.images()
    store.prepare()
    broker = RabbitBroker(settings.required("RABBITMQ_URL"), routes)
    signal.signal(signal.SIGTERM, lambda *_: broker.stop())
    logging.getLogger(__name__).info("Worker ready with %s", provider.name)
    try:
        broker.run(EnrichPost(provider, images, store, store, broker, store, SystemClock(), settings.limits()))
    except KeyboardInterrupt:
        pass
    finally:
        broker.close()


if __name__ == "__main__":
    main()
