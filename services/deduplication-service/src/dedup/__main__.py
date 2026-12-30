"""python -m dedup posts | reports | migrate | reindex | forget"""
import argparse
import logging
import signal
from datetime import UTC, datetime, timedelta

from . import settings
from .adapters.postgres import Index, connect, migrate

log = logging.getLogger(__name__)
KEEP_CLOSED_DAYS = 120  # longer than the window in which a post can match


def reindex() -> None:
    """Builds the vectors of the configured model beside the active ones, and changes to it only when none is missing."""
    model = settings.embedder()
    with connect(settings.required("DATABASE_URL")) as db:
        index, count = Index(db, model.name, model.dimensions), 0
        index.register_model()
        while not index.activate_model():
            for kind, ref_id, text in index.missing_embeddings(100):
                index.fill_embedding(kind, ref_id, text, model.embed(text))
                count += 1
    log.info("%d vectors created. Active model: %s", count, model.name)


def posts() -> None:
    from .adapters.rabbitmq import RabbitPublisher, RabbitWorker
    from .worker import PostHandler, publish_pending

    url, open_service = settings.required("RABBITMQ_URL"), settings.opener()
    publisher = RabbitPublisher(url, settings.route("ASSESSED_ROUTE"))
    with open_service() as service:
        service.index.register_model()
        publish_pending(service.index, publisher)
    worker = RabbitWorker(url, settings.required("DEDUPLICATION_QUEUE"), settings.route("RETRY_ROUTE"), settings.route("DEAD_LETTER_ROUTE"))
    signal.signal(signal.SIGTERM, lambda *_: worker.stop())
    log.info("Ready for posts")
    try:
        worker.run(PostHandler(open_service, publisher))
    finally:
        worker.close()
        publisher.close()


def reports() -> None:
    from .adapters.kafka import ReportFollower
    from .adapters.rabbitmq import RabbitPublisher

    open_service = settings.opener()
    with open_service() as service:
        service.index.register_model()
    publisher = RabbitPublisher(settings.required("RABBITMQ_URL"), settings.route("ASSESSED_ROUTE"))
    follower = ReportFollower(settings.kafka(), settings.required("REPORTS_KAFKA_TOPIC"), open_service, publisher)
    signal.signal(signal.SIGTERM, lambda *_: follower.stop())
    log.info("Ready for reports")
    try:
        follower.run()
    finally:
        follower.close()
        publisher.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="dedup")
    parser.add_argument("command", choices=["posts", "reports", "migrate", "reindex", "forget"])
    command = parser.parse_args().command
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for name in ("pika", "httpx"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    if command == "migrate":
        with connect(settings.required("DATABASE_URL")) as db:
            log.info("Migrations applied: %s", migrate(db) or "none")
    elif command == "forget":
        with connect(settings.required("DATABASE_URL")) as db:
            log.info("Closed reports deleted: %d", Index(db, "", 0).forget(datetime.now(UTC) - timedelta(days=KEEP_CLOSED_DAYS)))
    else:
        {"posts": posts, "reports": reports, "reindex": reindex}[command]()


if __name__ == "__main__":
    main()
