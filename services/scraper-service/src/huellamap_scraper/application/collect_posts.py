"""Caso de uso: recolectar lo nuevo de cada grupo y guardar copia de sus fotos."""
import asyncio
import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from ..domain.coverage import EARLIEST, extend, pending_from
from ..domain.identity import protect
from ..domain.models import StoredImage
from .ports import (
    CheckpointRepository,
    FeedSource,
    ImageDownloader,
    ImageRejected,
    ImageStorage,
    IncompleteReading,
    PostRepository,
    ReadyPosts,
    RunProgress,
    SessionExpired,
    Telemetry,
)

log = logging.getLogger(__name__)

OVERLAP = timedelta(minutes=15)  # se relee este margen por si algo se aprobó tarde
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
        earliest: datetime = EARLIEST,
        ready: ReadyPosts | None = None,
        run_id: UUID | None = None,
        telemetry: Telemetry | None = None,
        overlap: timedelta = OVERLAP,
    ):
        self.source = source
        self.posts = posts
        self.checkpoints = checkpoints
        self.downloader = downloader
        self.images = images
        self.earliest, self.overlap = earliest, overlap
        self.ready = ready
        self.run_id = run_id or uuid4()
        self.telemetry = telemetry
        self.progress = RunProgress()
        self.reason: str | None = None  # el código del último fallo

    async def run(self, group_keys: list[str], monitored: set[str]) -> int:
        """Procesa los grupos uno por uno y devuelve cuántos fallaron."""
        failed = 0
        self.progress = RunProgress(sources_total=len(group_keys))
        self._report("STARTED")
        for number, key in enumerate(group_keys, 1):
            log.info("[%d/%d] %s", number, len(group_keys), key)
            try:
                await self._collect_group(key, monitored | self.checkpoints.group_ids())
            except SessionExpired as exc:
                # La misma sesión fallaría en los demás, e insistir puede bloquear la cuenta.
                failed += len(group_keys) - number + 1
                self.reason = "SESSION_EXPIRED"
                log.error("  %s", exc)
                self.progress = replace(self.progress, failures=failed)
                break
            except Exception as exc:  # un grupo con problemas no frena a los demás
                failed += 1
                self.reason = "INCOMPLETE_READING" if isinstance(exc, IncompleteReading) else "SOURCE_FAILED"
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

    async def _collect_group(self, key: str, monitored: set[str]) -> None:
        # Se fija antes de abrir el grupo: lo que se publique durante la lectura queda para la siguiente.
        until, cutoffs = datetime.now(timezone.utc), {}

        def cutoff_for(group_id: str) -> datetime:
            cutoffs[group_id] = pending_from(self.checkpoints.get(group_id), until, self.overlap, self.earliest)
            return cutoffs[group_id]

        feed = await self.source.read_group(key, monitored, cutoff_for)
        added = self.posts.add_new([protect(post) for post in feed.posts])
        self.progress = replace(self.progress, posts_found=self.progress.posts_found + len(feed.posts),
                                posts_stored=self.progress.posts_stored + added)
        log.info(
            "  %s: %d originales nuevas, %d repetidas, %d descartadas",
            feed.group_name, added, len(feed.posts) - added, feed.discarded,
        )
        if not feed.complete:
            # No se avanza el checkpoint, así la próxima corrida cubre el hueco.
            raise IncompleteReading("lectura incompleta; se repetirá en la próxima corrida")
        since = cutoffs[feed.group_id]
        self.checkpoints.save(feed.group_id, key, extend(self.checkpoints.get(feed.group_id), since, until))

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
