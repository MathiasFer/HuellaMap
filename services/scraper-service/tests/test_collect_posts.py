import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from huellamap_scraper.adapters.storage.local import (
    JsonCheckpointRepository,
    JsonPostRepository,
    LocalImageStorage,
)
from huellamap_scraper.application.collect_posts import OVERLAP, CollectPosts
from huellamap_scraper.application.ports import GroupFeed
from huellamap_scraper.domain.models import Image, Post, Share, SourceType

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
        self.cutoffs.append(cutoff_for(key))
        posts = [p for p in self.posts if p.source_id == key]
        return GroupFeed(key, "Grupo", NOW, self.complete, posts=posts)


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
        self.assertEqual(source.cutoffs, [START, NOW - OVERLAP])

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

    async def test_one_failing_group_does_not_stop_the_rest(self):
        with self.assertLogs(level="ERROR"):
            failed = await self.collect(FakeSource([post("1")]), FakeDownloader(), ("roto", "100"))
        self.assertEqual((failed, len(self.saved())), (1, 1))
