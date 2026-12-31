"""Collects only when an administrator asks for it. There is no schedule: the API stores the request and this process takes it."""
import asyncio
import logging
import signal
import threading
from contextlib import nullcontext
from datetime import date
from uuid import UUID

import psycopg

from .adapters.http_images import CleanImageDownloader, HttpImageDownloader
from .adapters.mqtt import MqttTelemetry
from .adapters.postgres import connect
from .adapters.postgres.repositories import (
    PostgresCheckpoints,
    PostgresOutbox,
    PostgresPosts,
    PostgresRuns,
    RunActive,
    single_run,
)
from .adapters.rabbitmq import RabbitPublisher
from .adapters.source_file import load
from .adapters.storage.s3 import S3ImageStorage
from .application.collect_posts import CollectPosts
from .application.ports import ImageDownloader, RunProgress, Telemetry
from .application.reliability import PatientFeedSource
from .application.relay import relay
from .config import Settings

log = logging.getLogger(__name__)
MAX_SCROLLS = 250  # por grupo


def s3_client(settings: Settings):
    import boto3
    from botocore.config import Config

    return boto3.client("s3", endpoint_url=settings.s3_endpoint, config=Config(
        connect_timeout=5, read_timeout=30, max_pool_connections=10, retries={"max_attempts": 3, "mode": "standard"},
        s3={"addressing_style": "path"} if settings.s3_endpoint else None))


def facebook(settings: Settings):
    from .adapters.facebook.browser import FacebookFeedSource

    return FacebookFeedSource(settings.cookies_file, True, MAX_SCROLLS)


class RecordedTelemetry:
    """Keeps the progress in PostgreSQL, which is in the backups, and sends the same to MQTT."""

    def __init__(self, runs: PostgresRuns, run_id: UUID, telemetry: Telemetry | None):
        self.runs, self.run_id, self.telemetry = runs, run_id, telemetry

    def report(self, stage: str, progress: RunProgress, outcome: str | None = None) -> None:
        self.runs.save_progress(self.run_id, progress)
        if self.telemetry:
            self.telemetry.report(stage, progress, outcome)


def send_events(settings: Settings) -> tuple[int, int]:
    publisher = RabbitPublisher(settings.rabbitmq_url, settings.event_exchange, settings.event_routing_key)
    try:
        with connect(settings.database_url) as connection:
            return relay(PostgresOutbox(connection), publisher)
    finally:
        publisher.close()


async def _collect(connection, settings: Settings, run_id: UUID, keys: list[str], open_source, downloader: ImageDownloader,
                   telemetry: Telemetry) -> tuple[int, str | None]:
    posts = PostgresPosts(connection)
    async with open_source(settings) as source:
        work = CollectPosts(
            PatientFeedSource(source), posts, PostgresCheckpoints(connection), CleanImageDownloader(downloader),
            S3ImageStorage(s3_client(settings), settings.s3_bucket, posts.find_photo), ready=posts, run_id=run_id,
            telemetry=telemetry, overlap=settings.overlap)
        return await work.run(keys, set(keys)), work.reason


def execute(connection, settings: Settings, run_id: UUID, open_source=facebook, downloader: ImageDownloader | None = None) -> str:
    """One requested collection. It always leaves a final state, and returns it."""
    runs, state, reason = PostgresRuns(connection), "FAILED", "UNEXPECTED"
    try:
        keys, refused = load(settings.sources_file, date.today())
        if not keys:
            reason = "NO_AUTHORIZED_SOURCES"
            return state
        with MqttTelemetry(settings.mqtt_url, run_id) if settings.mqtt_url else nullcontext() as mqtt:
            failed, reason = asyncio.run(_collect(connection, settings, run_id, keys, open_source, downloader or HttpImageDownloader(),
                                                  RecordedTelemetry(runs, run_id, mqtt)))
        if not failed:
            state, reason = "COMPLETED", "SOURCE_REFUSED" if refused else None
        return state
    except (KeyboardInterrupt, SystemExit):
        state, reason = "INTERRUPTED", "INTERRUPTED"
        raise
    except psycopg.OperationalError:
        raise  # the next start marks it as interrupted
    except Exception as error:
        reason = "UNEXPECTED"
        log.error("The collection failed: %s", type(error).__name__)  # the message could have private data
        return state
    finally:
        if not connection.closed:
            runs.finish(run_id, state, reason)


def announce_last(connection, settings: Settings) -> None:
    """The broker keeps nothing on disk. After a restoration, this gives back the last state of the backup to its subscribers."""
    last = PostgresRuns(connection).last_finished()
    if last and settings.mqtt_url:
        run_id, at, completed, progress = last
        with MqttTelemetry(settings.mqtt_url, run_id, heartbeat_seconds=None) as mqtt:
            mqtt.report("FINISHED", progress, "COMPLETED" if completed else "FAILED", at)


def run_once(connection, settings: Settings, **adapters) -> str | None:
    """Takes the request that is waiting, if there is one, and sends the pending events."""
    run_id = PostgresRuns(connection).claim()
    state = execute(connection, settings, run_id, **adapters) if run_id else None
    if settings.rabbitmq_url and PostgresOutbox(connection).waiting():
        send_events(settings)
    return state


def stop_on_signal() -> threading.Event:
    """KeyboardInterrupt, because psycopg then cancels the query that is running. The closing of the connection can still fail and hide
    it, so the event also remembers the order: after it, no request is taken."""
    stopping = threading.Event()

    def stop(*_):
        stopping.set()
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    return stopping


def serve(settings: Settings, stopping: threading.Event, poll_seconds: float = 5) -> None:
    while not stopping.is_set():
        try:
            with connect(settings.database_url) as connection, single_run(connection):
                PostgresRuns(connection).interrupt_abandoned()
                announce_last(connection, settings)
                log.info("Waiting for a request")
                while not stopping.is_set():
                    run_once(connection, settings)
                    stopping.wait(poll_seconds)
        except (psycopg.OperationalError, RunActive) as error:
            # During a deployment the previous worker may still be closing.
            log.warning("Not ready: %s", type(error).__name__)
            stopping.wait(poll_seconds)
