"""Punto de entrada: conecta los adaptadores con el caso de uso."""
import argparse
import asyncio
import json
import logging
import sys

from .adapters.facebook.browser import FacebookFeedSource
from .adapters.facebook.parser import group_key
from .adapters.http_images import HttpImageDownloader
from .adapters.storage.local import (
    JsonCheckpointRepository,
    JsonPostRepository,
    LocalImageStorage,
)
from .application.collect_posts import CollectPosts
from .config import Settings


async def collect(args, settings: Settings) -> int:
    urls = json.loads(settings.groups_file.read_text(encoding="utf-8"))
    keys = [group_key(url) for url in urls]
    if None in keys:
        raise SystemExit("groups.json tiene una URL que no es de un grupo")
    selected = [k for k in keys if args.only in (None, k)]
    if not selected:
        raise SystemExit(f"{args.only} no está en groups.json")

    async with FacebookFeedSource(settings.cookies_file, args.headless, args.max_scrolls) as source:
        return await CollectPosts(
            source=source,
            posts=JsonPostRepository(settings.data_dir / "posts.json"),
            checkpoints=JsonCheckpointRepository(settings.data_dir / "state.json"),
            downloader=HttpImageDownloader(),
            images=LocalImageStorage(settings.data_dir),
            start_at=settings.start_at,
        ).run(selected, set(keys))


def main() -> None:
    parser = argparse.ArgumentParser(prog="huellamap_scraper")
    parser.add_argument("--headless", action="store_true", help="sin ventana (cron y Docker)")
    parser.add_argument("--only", metavar="ID", help="un solo grupo: ID o nombre de su URL")
    parser.add_argument("--max-scrolls", type=int, default=250, help="máximo por grupo")
    args = parser.parse_args()

    sys.stderr.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    sys.exit(1 if asyncio.run(collect(args, Settings.from_env())) else 0)


if __name__ == "__main__":
    main()
