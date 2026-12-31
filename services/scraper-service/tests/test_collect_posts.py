import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker

from huellamap_scraper.adapters.mqtt import MqttTelemetry
from huellamap_scraper.adapters.storage.local import (
    JsonCheckpointRepository,
    JsonPostRepository,
    LocalImageStorage,
)
from huellamap_scraper.application.collect_posts import OVERLAP, CollectPosts
from huellamap_scraper.application.ports import GroupFeed, SessionExpired
from huellamap_scraper.domain.models import Image, Post, Share, SourceType

CONTRACT = Path(__file__).resolve().parents[3] / "contracts/events/scraper-telemetry/v1/schema.json"
NOW = datetime.now(timezone.utc).replace(microsecond=0)
START = NOW - timedelta(days=1)


def post(post_id, group="100", photo="foto", shared_in=()):
    return Post(
        post_id, group, "Grupo", SourceType.GROUP, True, "https://fb/p", "texto", NOW, NOW,
        shared_in=[Share(g, "Grupo", f"en-{g}", "https://fb/s", NOW) for g in shared_in],
        images=[Image(f"https://cdn/{photo}.jpg?firma={group}{post_id}")],
    )


class FakeSource:
    def __init__(self, posts, complete=True):
        self.posts, self.complete, self.cutoffs = posts, complete, []

    async def read_group(self, key, monitored, cutoff_for):
        if key == "roto":
            raise RuntimeError("sin acceso")
        if key == "vencida":
            raise SessionExpired("vencida")
        self.cutoffs.append(cutoff_for(key))
        posts = [p for p in self.posts if p.source_id == key]
        return GroupFeed(key, "Grupo", self.complete, posts=posts)


class FakeDownloader:
    def __init__(self, fail=False):
        self.fail, self.calls = fail, 0

    def download(self, url):
        self.calls += 1
        if self.fail:
            raise OSError("caído")
        return b"jpg"


class CollectPostsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    async def collect(self, source, downloader, keys=("100",)):
        return await CollectPosts(
            source, JsonPostRepository(self.dir / "posts.json"),
            JsonCheckpointRepository(self.dir / "state.json"),
            downloader, LocalImageStorage(self.dir), START,
        ).run(list(keys), set(keys))

    def saved(self):
        return json.loads((self.dir / "posts.json").read_text(encoding="utf-8"))

    async def test_does_not_duplicate_and_resumes_from_checkpoint(self):
        source, downloader = FakeSource([post("1")]), FakeDownloader()
        await self.collect(source, downloader)
        source.posts = [post("1"), post("2")]
        await self.collect(source, downloader)
        self.assertEqual({p["post_id"] for p in self.saved()}, {"1", "2"})
        self.assertEqual(source.cutoffs[0], START)
        self.assertLess(abs(source.cutoffs[1] - (datetime.now(timezone.utc) - OVERLAP)), timedelta(minutes=1))

    async def test_reposts_become_one_original_with_its_shares(self):
        source = FakeSource([post("1", shared_in=["100"]), post("1", shared_in=["200"]), post("1")])
        await self.collect(source, FakeDownloader())
        await self.collect(source, FakeDownloader())
        self.assertEqual(len(self.saved()), 1)
        self.assertEqual([s["source_id"] for s in self.saved()[0]["shared_in"]], ["100", "200"])

    async def test_same_photo_is_stored_once(self):
        downloader = FakeDownloader()
        source = FakeSource([post("1"), post("1", group="200")])
        await self.collect(source, downloader, ("100", "200"))
        self.assertEqual(downloader.calls, 1)
        self.assertEqual({p["images"][0]["storage_key"] for p in self.saved()}, {"images/foto.jpg"})
        self.assertTrue((self.dir / "images/foto.jpg").exists())

    async def test_failed_image_is_retried_next_run(self):
        source = FakeSource([post("1")])
        await self.collect(source, FakeDownloader(fail=True))
        self.assertIsNone(self.saved()[0]["images"][0]["storage_key"])
        await self.collect(source, FakeDownloader())
        self.assertEqual(self.saved()[0]["images"][0]["storage_key"], "images/foto.jpg")

    async def test_incomplete_group_keeps_posts_but_not_checkpoint(self):
        with self.assertLogs(level="ERROR"):
            failed = await self.collect(FakeSource([post("1")], complete=False), FakeDownloader())
        self.assertEqual(failed, 1)
        self.assertEqual(len(self.saved()), 1)
        self.assertFalse((self.dir / "state.json").exists())

    async def test_an_expired_session_does_not_try_the_other_groups(self):
        source = FakeSource([post("1")])
        with self.assertLogs(level="ERROR"):
            failed = await self.collect(source, FakeDownloader(), ("vencida", "100"))
        self.assertEqual((failed, source.cutoffs), (2, []))

    async def test_one_failing_group_does_not_stop_the_rest(self):
        with self.assertLogs(level="ERROR"):
            failed = await self.collect(FakeSource([post("1")]), FakeDownloader(), ("roto", "100"))
        self.assertEqual((failed, len(self.saved())), (1, 1))

    async def test_the_telemetry_only_has_counts_and_follows_the_contract(self):
        telemetry, messages = MqttTelemetry("mqtt://localhost:1/local/scraper/telemetry", uuid4()), []
        telemetry._client = Mock(publish=lambda topic, body, **_: messages.append((topic, json.loads(body))))
        with self.assertLogs(level="ERROR"):
            await CollectPosts(FakeSource([post("1"), post("1")]), JsonPostRepository(self.dir / "posts.json"),
                               JsonCheckpointRepository(self.dir / "state.json"), FakeDownloader(), LocalImageStorage(self.dir),
                               START, telemetry=telemetry).run(["roto", "100"], {"100"})
        telemetry._publish("heartbeat", {"type": "HEARTBEAT"})
        schema = Draft202012Validator(json.loads(CONTRACT.read_text(encoding="utf-8")), format_checker=FormatChecker())
        for _, message in messages:
            schema.validate(message)
        self.assertEqual([m["type"] for _, m in messages], ["STARTED", "PROGRESS", "PROGRESS", "FINISHED", "HEARTBEAT"])
        self.assertEqual({key: value for key, value in messages[3][1].items() if key not in ("runId", "at")}, {
            "schemaVersion": 1, "type": "FINISHED", "sourcesTotal": 2, "sourcesDone": 2, "postsFound": 2, "postsStored": 1,
            "failures": 1, "outcome": "FAILED"})
        self.assertNotIn("Grupo", repr(messages))

    async def test_a_broker_that_does_not_answer_never_stops_a_run(self):
        with patch("huellamap_scraper.adapters.mqtt.CLOSE_SECONDS", 0.2), self.assertLogs(level="WARNING"):
            with MqttTelemetry("mqtt://user:key@127.0.0.1:1/local/scraper/telemetry", uuid4()) as telemetry:
                failed = await CollectPosts(FakeSource([post("1")]), JsonPostRepository(self.dir / "posts.json"),
                                            JsonCheckpointRepository(self.dir / "state.json"), FakeDownloader(),
                                            LocalImageStorage(self.dir), START, telemetry=telemetry).run(["100"], {"100"})
        self.assertEqual((failed, len(self.saved())), (0, 1))
