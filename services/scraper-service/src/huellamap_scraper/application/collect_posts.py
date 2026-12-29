"""Caso de uso: recolectar lo nuevo de cada grupo y guardar copia de sus fotos."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from .ports import (
    CheckpointRepository,
    FeedSource,
    ImageDownloader,
    ImageStorage,
    PostRepository,
)

log = logging.getLogger(__name__)

OVERLAP = timedelta(hours=6)  # se relee este margen por si algo se aprobó tarde
IMAGE_RETRY_WINDOW = timedelta(days=7)  # después, el enlace de Facebook ya caducó
PARALLEL_DOWNLOADS = 8


class CollectPosts:
    def __init__(
        self,
        source: FeedSource,
        posts: PostRepository,
        checkpoints: CheckpointRepository,
        downloader: ImageDownloader,
        images: ImageStorage,
        start_at: datetime,
    ):
        self.source = source
        self.posts = posts
        self.checkpoints = checkpoints
        self.downloader = downloader
        self.images = images
        self.start_at = start_at

    async def run(self, group_keys: list[str], monitored: set[str]) -> int:
        """Procesa los grupos uno por uno y devuelve cuántos fallaron."""
        failed = 0
        for number, key in enumerate(group_keys, 1):
            log.info("[%d/%d] %s", number, len(group_keys), key)
            try:
                await self._collect_group(key, monitored | self.checkpoints.group_ids())
            except Exception as exc:  # un grupo con problemas no frena a los demás
                failed += 1
                log.error("  %s: %s", key, exc)
        await self.save_pending_images()
        return failed

    def cutoff_for(self, group_id: str) -> datetime:
        last = self.checkpoints.last_published_at(group_id, self.start_at)
        return max(self.start_at, last - OVERLAP) if last else self.start_at

    async def _collect_group(self, key: str, monitored: set[str]) -> None:
        feed = await self.source.read_group(key, monitored, self.cutoff_for)
        added = self.posts.add_new(feed.posts)
        log.info(
            "  %s: %d originales nuevas, %d repetidas, %d descartadas",
            feed.group_name, added, len(feed.posts) - added, feed.discarded,
        )
        if not feed.complete:
            # No se avanza el checkpoint, así la próxima corrida cubre el hueco.
            raise RuntimeError("lectura incompleta; se repetirá en la próxima corrida")
        self.checkpoints.save(feed.group_id, self.start_at, feed.newest_at)

    async def save_pending_images(self) -> None:
        """Incluye las que fallaron en corridas anteriores y cuyo enlace sigue vigente."""
        posts = self.posts.with_pending_images(datetime.now(timezone.utc) - IMAGE_RETRY_WINDOW)
        pending = [image for post in posts for image in post.images if not image.storage_key]
        if not pending:
            return
        limit = asyncio.Semaphore(PARALLEL_DOWNLOADS)

        async def store(key: str, url: str) -> bool:
            async with limit:
                try:
                    await asyncio.to_thread(self._store_image, key, url)
                    return True
                except Exception as exc:
                    log.warning("  imagen %s: %s", key, exc)
                    return False

        urls = {image.key: image.url for image in pending}
        results = await asyncio.gather(*(store(key, url) for key, url in urls.items()))
        stored = {key for key, ok in zip(urls, results) if ok}
        for image in pending:
            if image.key in stored:
                image.storage_key = image.key
        self.posts.update(posts)
        log.info("Imágenes: %d guardadas, %d con error", len(stored), len(urls) - len(stored))

    def _store_image(self, key: str, url: str) -> None:
        if not self.images.exists(key):
            self.images.save(key, self.downloader.download(url))
