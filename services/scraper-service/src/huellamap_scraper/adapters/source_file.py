"""Reads the authorized sources. The file is private: it is never part of the repository or of the image."""
import json
import logging
from datetime import date
from pathlib import Path

from ..domain.sources import UnauthorizedSource, authorize
from .facebook.parser import group_key

log = logging.getLogger(__name__)


def load(path: Path, today: date) -> tuple[list[str], int]:
    """The groups that may be read, and how many entries were refused."""
    entries = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(entries, list):
        raise SystemExit("The sources file must be a list")
    keys, refused = [], 0
    for number, entry in enumerate(entries, 1):
        try:
            url = entry.get("url") if isinstance(entry, dict) else None
            keys.append(authorize(entry, group_key(url) if isinstance(url, str) else None, today).key)
        except UnauthorizedSource as reason:
            refused += 1
            log.error("Source %d refused: %s", number, reason)
    return keys, refused
