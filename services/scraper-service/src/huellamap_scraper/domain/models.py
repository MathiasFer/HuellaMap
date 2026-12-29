"""Entidades del dominio. No dependen de Facebook, de archivos ni de AWS."""
import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from urllib.parse import urlparse


class SourceType(StrEnum):
    GROUP = "GROUP"
    PROFILE = "PROFILE"  # perfil o página


@dataclass(frozen=True)
class StoredImage:
    """Nuestra copia de una foto, ya limpia."""
    storage_key: str
    sha256: str
    size_bytes: int


@dataclass
class Image:
    url: str  # enlace original; caduca en pocos días
    storage_key: str | None = None  # ubicación de nuestra copia; None = pendiente
    sha256: str | None = None
    size_bytes: int | None = None
    rejected: bool = False  # no es una imagen segura, o su enlace caducó: no se reintenta

    @property
    def key(self) -> str:
        """Clave estable: la misma foto compartida en varios posts se guarda una sola vez."""
        name = urlparse(self.url).path.rsplit("/", 1)[-1]
        if not re.fullmatch(r"\w[\w-]*\.(?:jpe?g|png|webp|gif)", name, re.ASCII):
            name = hashlib.sha256(self.url.encode()).hexdigest() + ".jpg"
        return f"images/{name}"


@dataclass
class Share:
    """Una vez que la publicación original fue compartida en uno de nuestros grupos."""
    source_id: str
    source_name: str
    post_id: str
    post_url: str
    published_at: datetime


@dataclass
class Post:
    """Una publicación original. Las veces que se compartió van en `shared_in`."""
    post_id: str
    source_id: str
    source_name: str | None  # None en perfiles: puede ser una persona
    source_type: SourceType
    is_monitored_source: bool  # True = salió en uno de los grupos de nuestra lista
    post_url: str
    description: str
    published_at: datetime
    collected_at: datetime
    sensitive_info_types: list[str] = field(default_factory=list)
    shared_in: list[Share] = field(default_factory=list)
    images: list[Image] = field(default_factory=list)
    platform: str = "FACEBOOK"

    @property
    def identity(self) -> tuple[str, str, str]:
        return self.platform, self.source_id, self.post_id

    @property
    def has_sensitive_info(self) -> bool:
        return bool(self.sensitive_info_types)

    def add_shares(self, shares: list[Share]) -> None:
        known = {(s.source_id, s.post_id) for s in self.shared_in}
        self.shared_in += [s for s in shares if (s.source_id, s.post_id) not in known]
