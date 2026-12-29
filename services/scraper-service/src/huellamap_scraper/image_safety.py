"""Turns untrusted image bytes into a clean JPEG. Used by the scraper and by the Lambda, so both give the same result.

It only needs Pillow: do not import the rest of the scraper here.
"""
import hashlib
import warnings
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

VERSION = "1"
FORMATS = ("JPEG", "PNG", "WEBP", "GIF")
MAX_INPUT_BYTES = 20 * 1024 * 1024
MAX_OUTPUT_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 40_000_000
MAX_SIDE = 1600


class UnsafeImage(ValueError):
    """The same bytes will always be rejected."""


@dataclass(frozen=True)
class CleanImage:
    content: bytes
    sha256: str
    width: int
    height: int
    content_type: str = "image/jpeg"


def clean(content: bytes) -> CleanImage:
    """Checks the real format, applies the rotation and rebuilds the pixels, so EXIF, GPS, comments and hidden data are lost."""
    if not content or len(content) > MAX_INPUT_BYTES:
        raise UnsafeImage("empty_or_too_large")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(content), formats=FORMATS) as image:
                if image.width * image.height > MAX_PIXELS:
                    raise UnsafeImage("too_many_pixels")
                image.load()
                upright = ImageOps.exif_transpose(image).convert("RGBA")
    except UnsafeImage:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, Image.DecompressionBombWarning, OSError, SyntaxError,
            ValueError) as error:
        raise UnsafeImage("not_a_valid_image") from error
    upright.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    flat = Image.new("RGB", upright.size, "white")
    flat.paste(upright, mask=upright.getchannel("A"))
    output = BytesIO()
    flat.save(output, "JPEG", quality=85, optimize=True)
    data = output.getvalue()
    if len(data) > MAX_OUTPUT_BYTES:
        raise UnsafeImage("output_too_large")
    return CleanImage(data, hashlib.sha256(data).hexdigest(), *flat.size)
