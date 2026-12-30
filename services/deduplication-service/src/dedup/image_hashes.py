"""Hashes of the look of an image. They survive another size or compression, not a crop or another photo of the same animal."""
import hashlib
from io import BytesIO

import numpy as np
from PIL import Image

from .domain import ImageHash

MAX_PIXELS = 40_000_000
_COSINES = np.cos(np.pi / 64 * (2 * np.arange(32) + 1)[None, :] * np.arange(8)[:, None])


def _number(bits) -> int:
    return int("".join("1" if bit else "0" for bit in bits.flatten()), 2)


def hashes(content: bytes) -> ImageHash:
    digest = hashlib.sha256(content).hexdigest()
    try:
        with Image.open(BytesIO(content), formats=("JPEG", "PNG", "WEBP")) as image:
            if image.width * image.height > MAX_PIXELS:
                return ImageHash(digest, None, None)
            gray = image.convert("L")
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        return ImageHash(digest, None, None)
    small = np.asarray(gray.resize((32, 32), Image.Resampling.LANCZOS), dtype=float)
    if small.std() < 8:  # one flat color: every flat image would look the same
        return ImageHash(digest, None, None)
    waves = (_COSINES @ small @ _COSINES.T).flatten()
    row = np.asarray(gray.resize((9, 8), Image.Resampling.LANCZOS), dtype=int)
    return ImageHash(digest, _number(waves > np.median(waves[1:])), _number(row[:, 1:] > row[:, :-1]))
