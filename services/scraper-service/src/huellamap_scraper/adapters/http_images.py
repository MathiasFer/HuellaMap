"""Descarga de imágenes por HTTPS (el CDN no pide sesión)."""
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from ..application.ports import ImageDownloader, ImageRejected
from ..image_safety import UnsafeImage, clean

MAX_BYTES = 20 * 1024 * 1024
CDN_HOSTS = (".fbcdn.net",)  # un enlace recolectado no puede llevar a la red interna


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


class HttpImageDownloader:
    def __init__(self, hosts: tuple[str, ...] = CDN_HOSTS):
        self._hosts = hosts
        self._opener = build_opener(_NoRedirects)

    def download(self, url: str) -> bytes:
        parts = urlsplit(url)
        if parts.scheme != "https" or not f".{parts.hostname or ''}".endswith(self._hosts) or parts.port not in (None, 443):
            raise ImageRejected("host_not_allowed")
        try:
            with self._opener.open(url, timeout=30) as response:
                content_type = response.headers.get_content_type()
                if not content_type.startswith("image/"):
                    raise ImageRejected("not_an_image")
                content = response.read(MAX_BYTES + 1)
        except HTTPError as error:
            raise OSError(f"http_{error.code}") from None  # sin la URL, que lleva una firma
        if not content or len(content) > MAX_BYTES:
            raise ImageRejected("empty_or_too_large")
        return content


class CleanImageDownloader:
    """Ninguna foto llega al almacenamiento con sus metadatos o su formato original."""

    def __init__(self, inner: ImageDownloader):
        self._inner = inner

    def download(self, url: str) -> bytes:
        try:
            return clean(self._inner.download(url)).content
        except UnsafeImage as error:
            raise ImageRejected(str(error)) from None
