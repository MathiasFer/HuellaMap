"""Punto de entrada: conecta los adaptadores con el caso de uso."""
import argparse
import asyncio
import logging
import sys
from contextlib import ExitStack
from datetime import date
from uuid import uuid4

from .adapters.http_images import CleanImageDownloader, HttpImageDownloader
from .adapters.source_file import load
from .adapters.storage.local import (
    JsonCheckpointRepository,
    JsonPostRepository,
    LocalImageStorage,
)
from .application.collect_posts import CollectPosts
from .application.reliability import PatientFeedSource
from .application.relay import relay
from .config import Settings

log = logging.getLogger(__name__)


def s3_client(settings: Settings):
    import boto3
    from botocore.config import Config

    return boto3.client("s3", endpoint_url=settings.s3_endpoint, config=Config(
        connect_timeout=5, read_timeout=30, max_pool_connections=10, retries={"max_attempts": 3, "mode": "standard"},
        s3={"addressing_style": "path"} if settings.s3_endpoint else None))


def stores(settings: Settings, context: ExitStack) -> dict:
    """PostgreSQL y S3, o el disco cuando no están configurados."""
    if not settings.database_url:
        return {"posts": JsonPostRepository(settings.data_dir / "posts.json"),
                "checkpoints": JsonCheckpointRepository(settings.data_dir / "state.json"),
                "images": LocalImageStorage(settings.data_dir)}
    from .adapters.postgres import connect
    from .adapters.postgres.repositories import PostgresCheckpoints, PostgresPosts, single_run
    from .adapters.storage.s3 import S3ImageStorage

    connection = context.enter_context(connect(settings.database_url))
    context.enter_context(single_run(connection))
    posts = PostgresPosts(connection)
    return {"posts": posts, "checkpoints": PostgresCheckpoints(connection), "ready": posts,
            "images": S3ImageStorage(s3_client(settings), settings.s3_bucket, posts.find_photo)}


async def collect(args, settings: Settings) -> int:
    from .adapters.facebook.browser import FacebookFeedSource

    keys, refused = load(settings.sources_file, date.today())
    selected = [k for k in keys if args.only in (None, k)]
    if not selected:
        raise SystemExit("No hay fuentes autorizadas para leer")
    run_id = uuid4()
    with ExitStack() as context:
        adapters = stores(settings, context)
        if settings.mqtt_url:
            from .adapters.mqtt import MqttTelemetry

            adapters["telemetry"] = context.enter_context(MqttTelemetry(settings.mqtt_url, run_id))
        async with FacebookFeedSource(settings.cookies_file, args.headless, args.max_scrolls) as source:
            return refused + await CollectPosts(
                source=PatientFeedSource(source), downloader=CleanImageDownloader(HttpImageDownloader()),
                start_at=settings.start_at, run_id=run_id, **adapters,
            ).run(selected, set(keys))


def send_events(settings: Settings) -> int:
    from .adapters.postgres import connect
    from .adapters.postgres.repositories import PostgresOutbox
    from .adapters.rabbitmq import RabbitPublisher

    publisher = RabbitPublisher(settings.rabbitmq_url, settings.event_exchange, settings.event_routing_key)
    try:
        with connect(settings.database_url) as connection:
            return relay(PostgresOutbox(connection), publisher)[1]
    finally:
        publisher.close()


def migrate_database(settings: Settings) -> int:
    from .adapters.postgres import connect, migrate

    with connect(settings.database_url) as connection:
        log.info("Migraciones aplicadas: %s", migrate(connection) or "ninguna")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="huellamap_scraper")
    parser.add_argument("command", nargs="?", default="collect", choices=["collect", "relay", "migrate"])
    parser.add_argument("--headless", action="store_true", help="sin ventana (cron y Docker)")
    parser.add_argument("--only", metavar="ID", help="un solo grupo: ID o nombre de su URL")
    parser.add_argument("--max-scrolls", type=int, default=250, help="máximo por grupo")
    args = parser.parse_args()

    sys.stderr.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("pika").setLevel(logging.CRITICAL)
    settings = Settings.from_env()
    if args.command != "collect" and not settings.database_url:
        raise SystemExit("Falta DATABASE_URL")
    if args.command == "migrate":
        sys.exit(migrate_database(settings))
    if args.command == "relay":
        if not settings.rabbitmq_url:
            raise SystemExit("Falta RABBITMQ_URL")
        sys.exit(1 if send_events(settings) else 0)
    failed = asyncio.run(collect(args, settings))
    if settings.database_url and settings.rabbitmq_url:
        failed += send_events(settings)  # lo no enviado queda en la base de datos
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
