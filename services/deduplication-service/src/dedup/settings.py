"""Everything from the environment. A wrong value stops the start, not the first message."""
import os
from contextlib import contextmanager

from .policy import Policy


def required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"Missing {name}")
    return value


def optional(name: str) -> str | None:
    return os.environ.get(name) or None


def route(name: str) -> tuple[str, str]:
    exchange, separator, key = required(name).partition(":")
    if not separator or not key:
        raise SystemExit(f"{name} must be exchange:key")
    return exchange, key


def policy() -> Policy:
    """Only the exact word enables it. Anything else that is not empty is a mistake."""
    value = os.environ.get("AUTO_PUBLICATION_ENABLED", "false")
    if value not in ("true", "false"):
        raise SystemExit("AUTO_PUBLICATION_ENABLED must be true or false")
    return Policy(enabled=value == "true")


def kafka() -> dict:
    names = {"KAFKA_BOOTSTRAP_SERVERS": "bootstrap.servers", "KAFKA_GROUP_ID": "group.id", "KAFKA_SECURITY_PROTOCOL": "security.protocol",
             "KAFKA_SSL_CA_FILE": "ssl.ca.location", "KAFKA_SSL_CERTIFICATE_FILE": "ssl.certificate.location",
             "KAFKA_SSL_KEY_FILE": "ssl.key.location"}
    required("KAFKA_BOOTSTRAP_SERVERS")
    return {"group.id": "deduplication-service"} | {key: value for name, key in names.items() if (value := optional(name))}


def embedder():
    from .adapters.embeddings import DEFAULT, LocalEmbedder
    return LocalEmbedder(optional("EMBEDDING_MODEL") or DEFAULT)


def opener():
    """A connection for each message: poolers close the ones that stay open without use."""
    import boto3
    from botocore.config import Config

    from .adapters.images import ReportImages, ReportsGeocoder, S3Images
    from .adapters.postgres import Index, connect
    from .service import Deduplicator

    dsn, model, chosen = required("DATABASE_URL"), embedder(), policy()
    endpoint, reports = optional("S3_ENDPOINT_URL"), optional("REPORTS_API_URL")
    posts = S3Images(boto3.client("s3", endpoint_url=endpoint, config=Config(
        connect_timeout=5, read_timeout=20, retries={"max_attempts": 3, "mode": "standard"},
        s3={"addressing_style": "path"} if endpoint else None)), required("S3_BUCKET"))
    images = ReportImages(reports, tuple(required("REPORTS_IMAGE_HOSTS").split(","))) if reports else None
    geocoder = ReportsGeocoder(reports, os.environ.get("GEOCODING_CONTEXT", "Ecuador")) if reports else None

    @contextmanager
    def open_service():
        with connect(dsn) as db:
            yield Deduplicator(Index(db, model.name, model.dimensions), model, posts, images, geocoder, policy=chosen)
    return open_service
