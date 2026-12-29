"""Everything from the environment. A wrong value stops the start, not the first message."""
import os

from .application import Limits


def required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"Missing {name}")
    return value


def route(name: str) -> tuple[str, str]:
    exchange, separator, key = required(name).partition(":")
    if not separator or not key:
        raise SystemExit(f"{name} must be exchange:key")
    return exchange, key


def limits() -> Limits:
    return Limits(max_attempts=int(os.environ.get("MAX_ATTEMPTS", 5)), timeout=float(os.environ.get("MODEL_TIMEOUT_SECONDS", 20)),
                  daily_calls=int(os.environ.get("DAILY_MODEL_CALLS", 200)))


def provider():
    """No default: nobody should believe that the local rules are a model, or pay for one by accident."""
    match required("MODEL_PROVIDER"):
        case "groq":
            from .adapters.groq import GroqProvider
            return GroqProvider(required("GROQ_API_KEY"), os.environ.get("GROQ_TEXT_MODEL") or "qwen/qwen3.8-27b",
                                os.environ.get("GROQ_VISION_MODEL") or "qwen/qwen3.8-27b")
        case "local-rules":
            from .adapters.local_rules import LocalRules
            return LocalRules()
        case other:
            raise SystemExit(f"Unknown MODEL_PROVIDER {other}")


def store():
    from .adapters.mongo import MongoStore, connect
    return MongoStore(connect(required("MONGODB_URL"))[os.environ.get("MONGODB_DATABASE") or "enrichment"])


def images():
    import boto3
    from botocore.config import Config

    from .adapters.s3 import S3Images
    endpoint = os.environ.get("S3_ENDPOINT_URL") or None
    return S3Images(boto3.client("s3", endpoint_url=endpoint, config=Config(
        connect_timeout=5, read_timeout=20, retries={"max_attempts": 3, "mode": "standard"},
        s3={"addressing_style": "path"} if endpoint else None)), required("S3_BUCKET"))
