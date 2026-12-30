"""Caso de uso: recolectar lo nuevo de cada grupo y guardar copia de sus fotos."""
import asyncio
import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from ..domain.identity import protect
from ..domain.models import StoredImage
from .ports import (
    CheckpointRepository,
    FeedSource,
    ImageDownloader,
    ImageRejected,
    ImageStorage,
    PostRepository,
    ReadyPosts,
    RunProgress,
    Telemetry,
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
        ready: ReadyPosts | None = None,
        run_id: UUID | None = None,
        telemetry: Telemetry | None = None,
    ):
        self.source = source
        self.posts = posts
        self.checkpoints = checkpoints
        self.downloader = downloader
        self.images = images
        self.start_at = start_at
        self.ready = ready
        self.run_id = run_id or uuid4()
        self.telemetry = telemetry
        self.progress = RunProgress()

    async def run(self, group_keys: list[str], monitored: set[str]) -> int:
        """Procesa los grupos uno por uno y devuelve cuántos fallaron."""
        failed = 0
        self.progress = RunProgress(sources_total=len(group_keys))
        self._report("STARTED")
        for number, key in enumerate(group_keys, 1):
            log.info("[%d/%d] %s", number, len(group_keys), key)
            try:
                await self._collect_group(key, monitored | self.checkpoints.group_ids())
            except Exception as exc:  # un grupo con problemas no frena a los demás
                failed += 1
                log.error("  %s: %s", key, exc)
            self.progress = replace(self.progress, sources_done=number, failures=failed)
            self._report("PROGRESS")
        await self.save_pending_images()
        if self.ready:
            now = datetime.now(timezone.utc)
            log.info("Eventos en cola: %d", self.ready.queue_ready(self.run_id, now, now - IMAGE_RETRY_WINDOW))
        self._report("FINISHED", "FAILED" if failed else "COMPLETED")
        return failed

    def _report(self, stage: str, outcome: str | None = None) -> None:
        if self.telemetry:
            self.telemetry.report(stage, self.progress, outcome)

    def cutoff_for(self, group_id: str) -> datetime:
        last = self.checkpoints.last_published_at(group_id, self.start_at)
        return max(self.start_at, last - OVERLAP) if last else self.start_at

    async def _collect_group(self, key: str, monitored: set[str]) -> None:
        feed = await self.source.read_group(key, monitored, self.cutoff_for)
        added = self.posts.add_new([protect(post) for post in feed.posts])
        self.progress = replace(self.progress, posts_found=self.progress.posts_found + len(feed.posts),
                                posts_stored=self.progress.posts_stored + added)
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
        pending = [image for post in posts for image in post.images if not image.storage_key and not image.rejected]
        if not pending:
            return
        limit = asyncio.Semaphore(PARALLEL_DOWNLOADS)

        async def store(key: str, url: str) -> StoredImage | ImageRejected | None:
            async with limit:
                try:
                    return await asyncio.to_thread(self._store_image, key, url)
                except ImageRejected as exc:
                    log.warning("  imagen rechazada: %s", exc)
                    return exc
                except Exception as exc:
                    log.warning("  imagen sin guardar: %s", type(exc).__name__)
                    return None

        urls = {image.key: image.url for image in pending}
        results = await asyncio.gather(*(store(key, url) for key, url in urls.items()))
        outcomes = dict(zip(urls, results))
        for image in pending:
            outcome = outcomes[image.key]
            if isinstance(outcome, StoredImage):
                image.storage_key = outcome.storage_key
                image.sha256, image.size_bytes = outcome.sha256, outcome.size_bytes
            elif isinstance(outcome, ImageRejected):
                image.rejected = True
        stored = sum(isinstance(outcome, StoredImage) for outcome in results)
        self.posts.update(posts)
        log.info("Imágenes: %d guardadas, %d con error", stored, len(urls) - stored)

    def _store_image(self, key: str, url: str) -> StoredImage:
        return self.images.find(key) or self.images.save(key, self.downloader.download(url))
