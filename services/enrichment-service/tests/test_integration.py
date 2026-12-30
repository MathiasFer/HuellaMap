"""Real MongoDB, RabbitMQ and S3 from compose.yaml. Without ENRICHMENT_INTEGRATION=1 they are skipped, never passed."""
import json
import os
import threading
from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import boto3
import pika
import pytest

from dev.topology import declare
from enrichment.adapters.mongo import MongoStore, connect
from enrichment.adapters.rabbitmq import RabbitBroker, Routes
from enrichment.adapters.s3 import S3Images
from enrichment.application import EnrichPost, Limits
from enrichment.domain import Status
from enrichment.ports import PermanentFailure, TransientFailure
from support import PHOTO, Clock, Provider, World, body, event
from test_enrichment import CAT_PHOTO, DOG

pytestmark = pytest.mark.skipif(os.environ.get("ENRICHMENT_INTEGRATION") != "1", reason="needs the local services of compose.yaml")
MONGO = "mongodb://enrichment:enrichment-local-only@127.0.0.1:27059/?authSource=admin"
RABBIT = "amqp://enrichment:enrichment-local-only@127.0.0.1:5689/"


@pytest.fixture
def store():
    client, name = connect(MONGO), f"test_{uuid4().hex}"
    store = MongoStore(client[name])
    store.prepare()
    yield store
    client.drop_database(name)
    client.close()


@pytest.fixture
def images():
    client = boto3.client("s3", endpoint_url="http://127.0.0.1:8369", aws_access_key_id="huellamap-local", region_name="us-east-1",
                          aws_secret_access_key="huellamap-local-storage-only")
    name = f"test-{uuid4().hex}"
    client.create_bucket(Bucket=name)
    key = event("x", photo=True)["payload"]["images"][0]["objectKey"]
    client.put_object(Bucket=name, Key=key, Body=PHOTO)
    yield S3Images(client, name)
    client.delete_object(Bucket=name, Key=key)
    client.delete_bucket(Bucket=name)


class Queues:
    def __init__(self):
        self.connection = pika.BlockingConnection(pika.URLParameters(RABBIT))
        self.channel, self.prefix = self.connection.channel(), f"test-{uuid4().hex}"
        names = declare(self.channel, self.prefix)
        self.routes = Routes(names["ENRICHMENT_QUEUE"], *(tuple(names[name].split(":")) for name in (
            "RETRY_ROUTE", "WAIT_ROUTE", "DEAD_LETTER_ROUTE", "ENRICHED_ROUTE")))

    def send(self, *messages):
        for message in messages:
            self.channel.basic_publish(self.prefix, "work", message if isinstance(message, bytes) else body(message),
                                       pika.BasicProperties(message_id="m-1", correlation_id="c-1", headers={"idempotency-key": "k-1"}))

    def read(self, name):
        found = []
        while (row := self.channel.basic_get(f"{self.prefix}.{name}", auto_ack=True))[0]:
            found.append((row[1], row[2]))
        return found

    def close(self):
        for name in ("work", "retry", "wait", "dead", "enriched"):
            self.channel.queue_delete(f"{self.prefix}.{name}")
        self.channel.exchange_delete(self.prefix)
        self.connection.close()


@pytest.fixture
def queues():
    queues = Queues()
    yield queues
    queues.close()


def work(queues, store, images, provider, idle=1, **limits):
    broker = RabbitBroker(RABBIT, queues.routes)
    broker.run(EnrichPost(provider, images, store, store, broker, store, Clock(), Limits(**{"first_delay": 0.05, **limits})), idle)
    broker.close()


def test_a_message_becomes_a_record_and_one_event(queues, store, images):
    message = event("photo", photo=True)
    provider = Provider([DOG], [CAT_PHOTO | {"species": None}])
    queues.send(message, message)
    work(queues, store, images, provider)
    post = store.get(UUID(message["payload"]["postId"]))
    [(properties, sent)] = queues.read("enriched")
    assert json.loads(sent)["payload"]["postId"] == str(post.postId) and post.status is Status.READY
    assert properties.headers["idempotency-key"] == str(post.postId) and properties.message_id == json.loads(sent)["eventId"]
    assert provider.calls == ["text", "image"] and store.is_published(post.postId) and not queues.read("dead") and not queues.read("work")


def test_a_failure_waits_returns_and_ends_well(queues, store, images):
    queues.send(event("recovers"))
    work(queues, store, images, Provider([TransientFailure("x"), "not json", DOG]))
    assert len(queues.read("enriched")) == 1 and not queues.read("dead")


def test_after_the_last_attempt_the_reason_goes_to_the_dead_letter_queue(queues, store, images):
    message = event("fails")
    queues.send(message, b"not an event")
    work(queues, store, images, Provider([TransientFailure("provider_503")]), max_attempts=3)
    letters = queues.read("dead")
    # The replay of HM-53 finds a dead letter by its message id and its idempotency key.
    assert {(properties.message_id, properties.correlation_id) for properties, _ in letters} == {("m-1", "c-1")}
    dead = {sent: properties.headers for properties, sent in letters}
    assert dead[body(message)] == {"idempotency-key": "k-1", "x-attempt": 3, "x-failure-reason": "provider_503 after 3 attempts"}
    assert dead[b"not an event"]["x-failure-reason"].startswith("invalid_message") and store.page(None, 10, 0) == ([], 0)


def test_the_daily_limit_does_not_hold_the_retries(queues, store, images):
    queues.send(event("one"), event("two", "Perro perdido ayer."))
    work(queues, store, images, Provider([DOG]), daily_calls=1)
    [(properties, _)] = queues.read("wait")
    assert properties.headers == {"idempotency-key": "k-1", "x-attempt": 1, "x-failure-reason": "daily_limit"} and int(properties.expiration) == 7200_000
    assert len(queues.read("enriched")) == 1


def test_a_worker_that_dies_before_the_confirmation_repeats_without_a_second_effect(queues, store, images):
    message = event("crash")
    queues.send(message)

    class Dies(Exception):
        pass
    broker = RabbitBroker(RABBIT, queues.routes)
    broker.acknowledge = lambda _: (_ for _ in ()).throw(Dies())
    provider = Provider([DOG])
    with pytest.raises(Dies):
        broker.run(EnrichPost(provider, images, store, store, broker, store, Clock()), 1)
    broker.close()
    work(queues, store, images, provider)
    assert len(queues.read("enriched")) == 1 and provider.calls == ["text"]


def test_a_missing_image_is_permanent(images):
    with pytest.raises(PermanentFailure, match="image_missing"):
        images.read("raw-posts/none.jpg")


def test_the_daily_limit_is_exact_with_several_workers(store):
    taken = []
    threads = [threading.Thread(target=lambda: taken.extend(store.take(date(2026, 12, 29), 25) for _ in range(10))) for _ in range(8)]
    [thread.start() for thread in threads], [thread.join() for thread in threads]
    assert sum(taken) == 25 and store.take(date(2026, 12, 30), 25) and not store.take(date(2026, 12, 31), 0)


def test_the_first_record_wins_and_the_pages_filter(store):
    world = World(Provider([DOG, {**DOG, "type": None}])).send(event("a"), event("b", "Perro perdido ayer."))
    first, second = world.posts.posts.values()
    assert store.add(first) == first and store.add(first.model_copy(update={"models": ("other",)})) == first
    store.add(second)
    assert store.page(Status.NEEDS_REVIEW, 10, 0) == ([second], 1) and store.page(None, 1, 0)[1] == 2


def test_a_database_that_does_not_answer_is_retried():
    from pymongo import MongoClient
    store = MongoStore(MongoClient("mongodb://127.0.0.1:1", serverSelectionTimeoutMS=200).x)
    with pytest.raises(TransientFailure, match="database_"):
        store.get(uuid4())
