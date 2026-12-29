"""Descarga de imágenes por HTTPS (el CDN no pide sesión)."""
from urllib.request import urlopen

MAX_BYTES = 20 * 1024 * 1024


class HttpImageDownloader:
    def download(self, url: str) -> bytes:
        if not url.startswith("https://"):
            raise ValueError("la imagen no usa https")
        with urlopen(url, timeout=30) as response:
            content_type = response.headers.get_content_type()
            if not content_type.startswith("image/"):
                raise ValueError(f"no es una imagen ({content_type})")
            content = response.read(MAX_BYTES + 1)
        if not content or len(content) > MAX_BYTES:
            raise ValueError("imagen vacía o demasiado grande")
        return content
