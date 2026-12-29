"""Configuración por variables de entorno, con valores por defecto para desarrollo local."""
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    cookies_file: Path
    groups_file: Path
    start_at: datetime

    @classmethod
    def from_env(cls) -> "Settings":
        home = Path(os.environ.get("HUELLAMAP_HOME") or Path(__file__).resolve().parents[2])
        start_at = datetime.fromisoformat(
            os.environ.get("HUELLAMAP_START_AT", "2026-12-28T00:00:00-05:00")
        )
        if start_at.tzinfo is None:
            raise ValueError("HUELLAMAP_START_AT necesita zona horaria, p. ej. ...T00:00:00-05:00")
        return cls(
            data_dir=Path(os.environ.get("HUELLAMAP_DATA_DIR") or home / "data"),
            cookies_file=Path(os.environ.get("HUELLAMAP_COOKIES_FILE") or home / "cookies.json"),
            groups_file=Path(os.environ.get("HUELLAMAP_GROUPS_FILE") or home / "groups.json"),
            start_at=start_at,
        )
