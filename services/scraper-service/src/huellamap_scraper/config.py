"""Configuración por variables de entorno, con valores por defecto para desarrollo local."""
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit


def _env(name: str) -> str | None:
    return os.environ.get(name) or None


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    cookies_file: Path
    sources_file: Path
    start_at: datetime
    database_url: str | None  # sin ella se guarda en disco, solo para desarrollo
    s3_bucket: str | None
    s3_endpoint: str | None
    rabbitmq_url: str | None
    event_exchange: str | None
    event_routing_key: str | None
    mqtt_url: str | None  # mqtts://usuario:clave@host:puerto/tema

    @classmethod
    def from_env(cls) -> "Settings":
        home = Path(os.environ.get("HUELLAMAP_HOME") or Path(__file__).resolve().parents[2])
        start_at = datetime.fromisoformat(
            os.environ.get("HUELLAMAP_START_AT", "2026-12-28T00:00:00-05:00")
        )
        if start_at.tzinfo is None:
            raise ValueError("HUELLAMAP_START_AT necesita zona horaria, p. ej. ...T00:00:00-05:00")
        settings = cls(
            data_dir=Path(os.environ.get("HUELLAMAP_DATA_DIR") or home / "data"),
            cookies_file=Path(os.environ.get("HUELLAMAP_COOKIES_FILE") or home / "cookies.json"),
            sources_file=Path(os.environ.get("HUELLAMAP_SOURCES_FILE") or home / "sources.json"),
            start_at=start_at,
            database_url=_env("DATABASE_URL"), s3_bucket=_env("S3_BUCKET"), s3_endpoint=_env("S3_ENDPOINT_URL"),
            rabbitmq_url=_env("RABBITMQ_URL"), event_exchange=_env("EVENT_EXCHANGE"), event_routing_key=_env("EVENT_ROUTING_KEY"),
            mqtt_url=_env("MQTT_URL"),
        )
        if bool(settings.database_url) != bool(settings.s3_bucket):
            raise ValueError("DATABASE_URL y S3_BUCKET van juntas")
        if len({bool(v) for v in (settings.rabbitmq_url, settings.event_exchange, settings.event_routing_key)}) > 1:
            raise ValueError("RABBITMQ_URL, EVENT_EXCHANGE y EVENT_ROUTING_KEY van juntas")
        if settings.mqtt_url and not (urlsplit(settings.mqtt_url).scheme in ("mqtt", "mqtts") and urlsplit(settings.mqtt_url).path.strip("/")):
            raise ValueError("MQTT_URL necesita el esquema mqtt o mqtts, y el tema como ruta")
        return settings
