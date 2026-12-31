"""Punto de entrada: conecta los adaptadores con el caso de uso."""
import argparse
import asyncio
import logging
import sys
from datetime import date

from .adapters.http_images import CleanImageDownloader, HttpImageDownloader
from .adapters.source_file import load
from .adapters.storage.local import (
    JsonCheckpointRepository,
    JsonPostRepository,
    LocalImageStorage,
)
from .application.collect_posts import CollectPosts
from .application.reliability import PatientFeedSource
from .config import Settings

log = logging.getLogger(__name__)


async def collect(args, settings: Settings) -> int:
    from .adapters.facebook.browser import FacebookFeedSource

    keys, refused = load(settings.sources_file, date.today())
    selected = [k for k in keys if args.only in (None, k)]
    if not selected:
        raise SystemExit("No hay fuentes autorizadas para leer")
    async with FacebookFeedSource(settings.cookies_file, args.headless, args.max_scrolls) as source:
        return refused + await CollectPosts(
            PatientFeedSource(source), JsonPostRepository(settings.data_dir / "posts.json"),
            JsonCheckpointRepository(settings.data_dir / "state.json"), CleanImageDownloader(HttpImageDownloader()),
            LocalImageStorage(settings.data_dir), overlap=settings.overlap,
        ).run(selected, set(keys))


def migrate_database(settings: Settings) -> int:
    from .adapters.postgres import connect, migrate

    with connect(settings.database_url) as connection:
        log.info("Migraciones aplicadas: %s", migrate(connection) or "ninguna")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="huellamap_scraper")
    parser.add_argument("command", nargs="?", default="worker", choices=["worker", "relay", "migrate", "collect"],
                        help="collect solo guarda en este equipo; con PostgreSQL, la recolección la pide un administrador")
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
    if args.command == "collect":
        if settings.database_url:
            raise SystemExit("Con PostgreSQL la recolección se pide desde Administración")
        sys.exit(1 if asyncio.run(collect(args, settings)) else 0)
    if args.command == "relay" and not settings.rabbitmq_url:
        raise SystemExit("Falta RABBITMQ_URL")
    from .worker import send_events, serve, stop_on_signal

    if args.command == "relay":
        sys.exit(1 if send_events(settings)[1] else 0)
    try:
        serve(settings, stop_on_signal())
    except KeyboardInterrupt:
        log.info("Detenido")  # la corrida quedó como interrumpida


if __name__ == "__main__":
    main()
