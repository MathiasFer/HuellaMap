import asyncio
from uuid import uuid4

import pytest

from huellamap_scraper.application.events import MAX_TEXT, post_collected
from huellamap_scraper.application.ports import SessionExpired
from huellamap_scraper.application.relay import relay, retry_delay
from huellamap_scraper.application.reliability import PatientFeedSource
from huellamap_scraper.domain.identity import protect
from tests.feed import NOW, SCHEMA, feed, fifty, from_profile, private_data, story


def event_of(raw, stored=True):
    [post] = feed([raw]).posts
    protect(post)
    for number, image in enumerate(post.images if stored else ()):
        image.storage_key, image.sha256, image.size_bytes = f"raw-posts/{number:064x}.jpg", f"{number:064x}", 10
    return post_collected(post, uuid4(), NOW)


def test_fifty_posts_follow_the_contract():
    events = [event_of(raw) for raw in fifty()]
    for event in events:
        SCHEMA.validate(event)
        assert not private_data(repr(event)) and "secret" not in repr(event)
    assert len({event["aggregateId"] for event in events}) == 50


def test_the_limits_of_the_contract():
    raw = story(1, photos=8)
    raw["comet_sections"]["content"]["story"]["message"]["text"] = "perro " * 2000
    event = event_of(raw)
    SCHEMA.validate(event)
    payload = event["payload"]
    assert (len(payload["images"]), payload["imageCount"], payload["textTruncated"]) == (5, 8, True) and len(payload["text"]) <= MAX_TEXT


def test_a_post_without_text_nor_images_has_no_event():
    raw = story(1)
    raw["comet_sections"]["content"]["story"]["message"]["text"] = ""
    assert event_of(raw, stored=False) is None and event_of(raw)["payload"]["text"] == ""


@pytest.mark.parametrize("change", [{"author": "x"}, {"sourceUrl": "https://example.org/?id=1"}, {"schemaVersion": 2},
                                    {"source": {"platform": "FACEBOOK", "type": "PROFILE", "monitored": False, "name": "Juana"}}], ids=str)
def test_the_contract_rejects(change):
    event = event_of(story(1, from_profile(1)))
    SCHEMA.validate(event)
    event["payload"].update(change)
    assert not SCHEMA.is_valid(event)


class Queue:
    def __init__(self, results):
        self.results = list(results)

    def deliver_next(self, send, delay):
        return self.results.pop(0) if self.results else None


class Nobody:
    publish = None


def test_the_relay_stops_when_the_broker_is_down():
    queue = Queue([True, False, True, False, False, False, True])
    assert relay(queue, Nobody) == (2, 4) and queue.results == [True]
    assert [retry_delay(n).total_seconds() for n in (0, 1, 50)] == [30, 60, 3600]


class Flaky:
    def __init__(self, *results):
        self.results = list(results)

    async def read_group(self, *_):
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def read(source, times=1):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    async def run():
        patient = PatientFeedSource(source, sleep=sleep)
        return [await patient.read_group("1", set(), None) for _ in range(times)]
    try:
        return asyncio.run(run()), waits
    except Exception as error:
        return error, waits


def test_a_source_that_fails_is_retried_later_each_time():
    assert read(Flaky(TimeoutError(), TimeoutError(), "ok")) == (["ok"], [30, 60])
    error, waits = read(Flaky(*[TimeoutError()] * 3))
    assert isinstance(error, TimeoutError) and waits == [30, 60]


def test_an_expired_session_is_not_retried_and_groups_have_a_pause():
    error, waits = read(Flaky(SessionExpired("x"), "ok"))
    assert isinstance(error, SessionExpired) and waits == []
    assert read(Flaky("a", "b"), times=2) == (["a", "b"], [20])
