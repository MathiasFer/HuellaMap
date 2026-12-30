"""Real PostgreSQL, S3 and RabbitMQ from compose.yaml. Without SCRAPER_INTEGRATION=1 they are skipped, never passed."""
import asyncio
import json
import os
import threading
from datetime import timedelta
from uuid import uuid4

import boto3
import paho.mqtt.client as mqtt
import pika
import psycopg
import pytest
from fastapi.testclient import TestClient

from huellamap_scraper.adapters.http_images import CleanImageDownloader
from huellamap_scraper.adapters.mqtt import MqttTelemetry
from huellamap_scraper.adapters.postgres import connect, migrate
from huellamap_scraper.adapters.postgres.repositories import PostgresCheckpoints, PostgresOutbox, PostgresPosts, single_run, status
from huellamap_scraper.adapters.rabbitmq import RabbitPublisher
from huellamap_scraper.adapters.storage.s3 import S3ImageStorage
from huellamap_scraper.application.collect_posts import OVERLAP, CollectPosts
from huellamap_scraper.application.ports import ImageRejected
from huellamap_scraper.application.relay import relay
from tests.feed import GROUP, NOW, SCHEMA, START, Downloader, Source, fifty, from_profile, private_data, story

pytestmark = pytest.mark.skipif(os.environ.get("SCRAPER_INTEGRATION") != "1", reason="needs the local services of compose.yaml")
ADMIN = os.environ.get("TEST_DATABASE_URL", "postgresql://scraper:scraper-local-only@127.0.0.1:5459/scraper")
S3 = os.environ.get("TEST_S3_URL", "http://127.0.0.1:8359")
RABBIT = os.environ.get("TEST_RABBITMQ_URL", "amqp://guest:guest@127.0.0.1:5679/")

TELEMETRY = os.environ.get("TEST_MQTT_URL", "127.0.0.1:1889")


@pytest.fixture
def dsn():
    name = f"test_{uuid4().hex}"
    with connect(ADMIN) as admin:
        admin.execute(f"CREATE DATABASE {name}")
        yield ADMIN.rsplit("/", 1)[0] + "/" + name
        admin.execute(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture
def db(dsn):
    with connect(dsn) as connection:
        assert migrate(connection) == [1]
        yield connection


@pytest.fixture(scope="session")
def bucket():
    client = boto3.client("s3", endpoint_url=S3, aws_access_key_id="huellamap-local", region_name="us-east-1",
                          aws_secret_access_key="huellamap-local-storage-only")
    name = f"test-{uuid4().hex}"
    client.create_bucket(Bucket=name)
    yield client, name
    for item in client.list_objects_v2(Bucket=name).get("Contents", []):
        client.delete_object(Bucket=name, Key=item["Key"])
    client.delete_bucket(Bucket=name)


@pytest.fixture
def queue():
    connection = pika.BlockingConnection(pika.URLParameters(RABBIT))
    channel, name = connection.channel(), f"test-{uuid4().hex}"
    channel.exchange_declare(name, "direct")
    channel.queue_declare(name)
    channel.queue_bind(name, name, "key")
    yield channel, name
    channel.queue_delete(name)
    channel.exchange_delete(name)
    connection.close()


def collect(db, bucket, stories, downloader=None, complete=True):
    posts, source = PostgresPosts(db), Source(stories, complete)
    failed = asyncio.run(CollectPosts(source, posts, PostgresCheckpoints(db), CleanImageDownloader(downloader or Downloader()),
                                      S3ImageStorage(*bucket, posts.find_photo), START, posts).run([GROUP], {GROUP}))
    return failed, source


def everything(db):
    tables = ("post", "post_share", "post_image", "checkpoint", "outbox")
    return repr([db.execute(f"SELECT t::text FROM {table} t").fetchall() for table in tables])


def test_fifty_posts_are_stored_once_and_give_one_event_each(db, bucket, queue):
    assert collect(db, bucket, fifty())[0] == 0
    first = status(db)
    assert (first["posts"], first["pendingEvents"], first["pendingImages"]) == (50, 50, 0)
    _, source = collect(db, bucket, fifty(), Downloader(AssertionError("must not download again")))
    assert status(db) == first | {"oldestCheckpoint": status(db)["oldestCheckpoint"]} and source.cutoff == NOW - OVERLAP
    stored = everything(db)
    assert not private_data(stored) and "sig=secret" not in stored and "fbcdn" not in stored

    channel, name = queue
    publisher = RabbitPublisher(RABBIT, name, "key")
    assert relay(PostgresOutbox(db), publisher) == (50, 0) and relay(PostgresOutbox(db), publisher) == (0, 0)
    publisher.close()
    client, bucket_name = bucket
    for _ in range(50):
        _, properties, body = channel.basic_get(name, auto_ack=True)
        event = json.loads(body)
        SCHEMA.validate(event)
        assert (properties.message_id, properties.headers["idempotency-key"]) == (event["eventId"], event["payload"]["postId"])
        for image in event["payload"]["images"]:
            assert client.head_object(Bucket=bucket_name, Key=image["objectKey"])["ContentLength"] == image["sizeBytes"]
    assert channel.basic_get(name, auto_ack=True)[0] is None


def test_reposts_become_one_original_with_its_shares(db, bucket):
    collect(db, bucket, [story(1, from_profile(1)), story(2, from_profile(1))])
    assert db.execute("SELECT count(*), (SELECT count(*) FROM post_share) FROM post").fetchone() == (1, 2)


def test_a_failed_image_holds_the_event_until_it_arrives_or_expires(db, bucket):
    collect(db, bucket, [story(1)], Downloader(OSError("down")))
    assert (status(db)["pendingImages"], status(db)["pendingEvents"]) == (1, 0)
    collect(db, bucket, [story(1)])
    assert (status(db)["pendingImages"], status(db)["pendingEvents"]) == (0, 1)

    collect(db, bucket, [story(2)], Downloader(OSError("down")))
    PostgresPosts(db).queue_ready(uuid4(), NOW, NOW + timedelta(days=1))
    images = db.execute("SELECT body->'payload'->'images', body->'payload'->'imageCount' FROM outbox ORDER BY created_at DESC LIMIT 1").fetchone()
    assert images == ([], 1)


def test_an_unsafe_image_does_not_block_the_post(db, bucket):
    collect(db, bucket, [story(1)], Downloader(ImageRejected("host_not_allowed")))
    assert db.execute("SELECT state, source_url FROM post_image").fetchone() == ("REJECTED", None) and status(db)["pendingEvents"] == 1


def test_an_incomplete_reading_keeps_the_posts_and_not_the_checkpoint(db, bucket):
    assert collect(db, bucket, [story(1)], complete=False)[0] == 1
    assert status(db)["posts"] == 1 and status(db)["sources"] == 0


def test_the_state_and_the_event_change_together(db, bucket):
    collect(db, bucket, [story(1)], Downloader(OSError("down")))
    db.execute("UPDATE post_image SET state = 'EXPIRED', source_url = NULL")
    db.execute("ALTER TABLE post ADD CONSTRAINT broken CHECK (event_state <> 'QUEUED')")
    with pytest.raises(psycopg.errors.CheckViolation):
        PostgresPosts(db).queue_ready(uuid4(), NOW, START)
    assert db.execute("SELECT event_state, (SELECT count(*) FROM outbox) FROM post").fetchone() == ("PENDING", 0)


def test_a_broker_failure_postpones_the_event(db, bucket):
    collect(db, bucket, [story(1)])
    publisher = RabbitPublisher(RABBIT, "missing-exchange", "key")
    assert relay(PostgresOutbox(db), publisher) == (0, 1) and relay(PostgresOutbox(db), publisher) == (0, 0)
    attempts, published, error = db.execute("SELECT attempts, published_at, last_error FROM outbox").fetchone()
    assert (attempts, published) == (1, None) and error


def test_an_event_that_no_queue_receives_is_not_marked(db, bucket, queue):
    collect(db, bucket, [story(1)])
    publisher = RabbitPublisher(RABBIT, queue[1], "nobody-listens")
    assert relay(PostgresOutbox(db), publisher) == (0, 1) and status(db)["pendingEvents"] == 1
    publisher.close()


def test_two_relays_never_send_the_same_event(db, dsn, bucket):
    collect(db, bucket, fifty()[40:])
    sent = []

    class Publisher:
        def publish(self, event):
            sent.append(event["eventId"])

    def work():
        with connect(dsn) as other:
            relay(PostgresOutbox(other), Publisher())
    threads = [threading.Thread(target=work) for _ in range(3)]
    [thread.start() for thread in threads], [thread.join() for thread in threads]
    assert len(sent) == len(set(sent)) == 10


def test_only_one_run_at_a_time(db, dsn):
    with connect(dsn) as other, single_run(db):
        with pytest.raises(RuntimeError), single_run(other):
            pass


def test_the_database_refuses_the_author_of_a_profile(db):
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute("INSERT INTO post VALUES (gen_random_uuid(),'FACEBOOK','5500','77','PROFILE','Juana',false,'https://fb/juana','x','{}','2',now(),now())")


def test_migrations_run_once_and_detect_a_change(db):
    assert migrate(db) == []
    db.execute("UPDATE schema_history SET checksum = 'other'")
    with pytest.raises(RuntimeError):
        migrate(db)


def test_the_api_gives_state_and_no_posts(db, dsn, bucket, monkeypatch):
    from huellamap_scraper.adapters.api import app
    collect(db, bucket, [story(1)])
    monkeypatch.setenv("DATABASE_URL", dsn)
    client = TestClient(app)
    assert client.get("/health/ready").json() == {"status": "UP"}
    assert client.get("/api/scraper/status").json()["posts"] == 1
    assert set(client.get("/openapi.json").json()["paths"]) == {"/health/live", "/health/ready", "/api/scraper/status"}
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody:secret-value@127.0.0.1:1/none")
    answer = client.get("/health/ready")
    assert answer.status_code == 503 and "secret-value" not in answer.text


def subscriber(user, password):
    """The answers of the broker to the connection and to the subscription, and the messages that arrive."""
    answers, received, ready = [], [], threading.Event()
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv5)
    client.username_pw_set(user, password) if user else None
    client.on_message = lambda _c, _d, message: None if message.retain else received.append((message.topic, json.loads(message.payload)))

    def connected(_client, _data, _flags, reason, _properties):
        answers.append(str(reason))
        if reason.is_failure:
            ready.set()
        else:
            client.subscribe("local/scraper/telemetry/#", qos=1)

    client.on_connect = connected
    client.on_subscribe = lambda _c, _d, _m, reasons, _p: (answers.append(str(reasons[0])), ready.set())
    host, port = TELEMETRY.split(":")
    client.connect(host, int(port))
    client.loop_start()
    assert ready.wait(10)
    return client, answers, received


def test_a_subscriber_sees_the_whole_run_and_a_failure(db, bucket):
    client, _, received = subscriber("monitor", "monitor-local-only")
    try:
        for source in (Source(fifty()), None):  # the second run dies before its first source
            run, posts = uuid4(), PostgresPosts(db)
            try:
                with MqttTelemetry(f"mqtt://scraper:scraper-local-only@{TELEMETRY}/local/scraper/telemetry", run, 0.1) as telemetry:
                    if source is None:
                        raise ValueError("synthetic")
                    asyncio.run(CollectPosts(source, posts, PostgresCheckpoints(db), CleanImageDownloader(Downloader()),
                                             S3ImageStorage(*bucket, posts.find_photo), START, posts, run, telemetry).run([GROUP], {GROUP}))
            except ValueError:
                pass
            mine = [m for m in received if m[1]["runId"] == str(run)]
            states = [m for topic, m in mine if topic.endswith("/run")]
            assert [m["type"] for m in states] == (["FINISHED"] if source is None else ["STARTED", "PROGRESS", "FINISHED"])
            assert (states[-1]["postsStored"], states[-1]["outcome"]) == ((0, "FAILED") if source is None else (50, "COMPLETED"))
            assert any(topic.endswith("/heartbeat") for topic, _ in mine)
    finally:
        client.disconnect()


@pytest.mark.parametrize(("user", "password"), [(None, None), ("monitor", "wrong")])
def test_a_client_without_a_valid_password_is_refused(user, password):
    client, answers, _ = subscriber(user, password)
    client.disconnect()
    assert answers == ["Not authorized"]


def test_the_scraper_does_not_receive_the_telemetry():
    """The broker accepts its subscription, but the ACL never delivers a message to it."""
    (scraper, _, nothing), (monitor, _, received) = subscriber("scraper", "scraper-local-only"), subscriber("monitor", "monitor-local-only")
    with MqttTelemetry(f"mqtt://scraper:scraper-local-only@{TELEMETRY}/local/scraper/telemetry", uuid4(), 0.1):
        threading.Event().wait(1)
    scraper.disconnect(), monitor.disconnect()
    assert received and nothing == []


def test_the_monitor_cannot_publish():
    client, _, received = subscriber("monitor", "monitor-local-only")
    reasons = []
    client.on_publish = lambda _c, _d, _m, reason, _p: reasons.append(str(reason))
    client.publish("local/scraper/telemetry/run", "{}", qos=1)
    for _ in range(50):
        if reasons:
            break
        threading.Event().wait(0.1)
    client.disconnect()
    assert reasons == ["Not authorized"] and received == []
