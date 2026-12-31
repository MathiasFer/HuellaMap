"""Puertos: lo que el caso de uso necesita del exterior."""
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from uuid import UUID

from ..domain.coverage import Coverage
from ..domain.models import Post, StoredImage


@dataclass
class GroupFeed:
    group_id: str
    group_name: str
    complete: bool  # False = pudo quedar un hueco sin leer
    discarded: int = 0  # reels, vacías y compartidos cuyo original ya no existe
    posts: list[Post] = field(default_factory=list)


@dataclass(frozen=True)
class RunProgress:
    """Solo cantidades: ni nombres de fuentes ni datos de publicaciones."""

    sources_total: int = 0
    sources_done: int = 0
    posts_found: int = 0
    posts_stored: int = 0
    failures: int = 0


class Telemetry(Protocol):
    def report(self, stage: str, progress: RunProgress, outcome: str | None = None) -> None:
        """Etapas: STARTED, PROGRESS y FINISHED, esta con COMPLETED o FAILED. Nunca lanza por un broker caído."""


class FeedSource(Protocol):
    async def read_group(
        self, group_key: str, monitored: set[str], cutoff_for: Callable[[str], datetime]
    ) -> GroupFeed:
        """Lee un grupo hasta la fecha que `cutoff_for` indique para su ID."""


class PostRepository(Protocol):
    def add_new(self, posts: list[Post]) -> int:
        """Guarda los que no existan (por `Post.identity`) y devuelve cuántos fueron.

        De los que ya existen solo se agregan las veces nuevas que se compartieron.
        """

    def with_pending_images(self, since: datetime) -> list[Post]:
        """Recolectados desde `since` y con alguna imagen sin guardar."""

    def update(self, posts: list[Post]) -> None: ...


class CheckpointRepository(Protocol):
    def group_ids(self) -> set[str]: ...

    def get(self, group_id: str) -> Coverage | None:
        """None si el grupo nunca se leyó completo."""

    def save(self, group_id: str, source_key: str, coverage: Coverage) -> None: ...


class IncompleteReading(RuntimeError):
    """No se llegó a la fecha de corte: el intervalo sigue pendiente."""


class SessionExpired(RuntimeError):
    """Reintentar no sirve: hace falta otra sesión."""


class ImageRejected(ValueError):
    """La foto nunca será válida, así que no se reintenta."""


class ImageDownloader(Protocol):
    def download(self, url: str) -> bytes:
        """Lanza ImageRejected si el contenido no es una imagen segura."""


class ImageStorage(Protocol):
    def find(self, key: str) -> StoredImage | None: ...

    def save(self, key: str, content: bytes) -> StoredImage: ...


class ReadyPosts(Protocol):
    def queue_ready(self, run_id: UUID, now: datetime, images_since: datetime) -> int:
        """Encola un evento por cada publicación completa. Devuelve cuántos."""
