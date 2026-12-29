"""Real PostgreSQL with pgvector behind a transaction pooler, RabbitMQ and Kafka, from compose.yaml. Without DEDUPLICATION_INTEGRATION=1
they are skipped, never passed."""
import json
import os
import threading
from contextlib import contextmanager
from datetime import timedelta
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pika
import psycopg
import pytest
from confluent_kafka import Producer
from confluent_kafka.admin import AdminClient, NewTopic

from dedup.adapters.kafka import ReportFollower
from dedup.adapters.postgres import Index, connect, migrate
from dedup.adapters.rabbitmq import RabbitPublisher, RabbitWorker
from dedup.contracts import enriched, native
from dedup.evaluate import picture
from dedup.policy import Policy
from dedup.ports import TransientFailure
from dedup.service import Deduplicator
from dedup.worker import DeadLetter, Done, PostHandler, Retry, publish_pending
from dev.topology import declare
from support import ASSESSED, CASES, NOW, Embedder, Images, Places, Publisher, enriched_event, post, report_event

pytestmark = pytest.mark.skipif(os.environ.get("DEDUPLICATION_INTEGRATION") != "1", reason="needs the local services of compose.yaml")
DIRECT, POOLED = (f"postgresql://dedup:dedup-local-only@127.0.0.1:{port}/" for port in (5472, 6472))
RABBIT, KAFKA = "amqp://dedup:dedup-local-only@127.0.0.1:5692/", "127.0.0.1:9172"


class World:
    def __init__(self, database):
        self.dsn, self.direct = POOLED + database, DIRECT + database
        self.embedder, self.images, self.photos, self.places, self.policy = Embedder(), Images(), Images(), Places(), Policy()

    @contextmanager
    def open(self):
        with connect(self.dsn) as db:
            yield Deduplicator(Index(db, self.embedder.name, self.embedder.dimensions), self.embedder, self.images, self.photos, self.places,
                               policy=self.policy)

    def assess(self, payload):
        """The result as the next service receives it."""
        with self.open() as service:
            service.assess(enriched(enriched_event(payload)))
            event = service.index.last_event(UUID(payload["postId"]))
        ASSESSED.validate(event)
        return event["payload"]

    def report(self, name, *args, **changes):
        with self.open() as service:
            return service.synchronize(native(report_event(name, *args, **changes)))

    def rows(self, sql, *values):
        with connect(self.direct) as db:
            return db.execute(sql, values).fetchall() if sql.startswith("SELECT") else db.execute(sql, values)


@pytest.fixture
def world():
    name = f"test_{uuid4().hex}"
    with psycopg.connect(DIRECT + "dedup", autocommit=True) as admin:
        admin.execute(f"CREATE DATABASE {name}")
        world = World(name)
        with connect(world.direct) as db:
            assert migrate(db) == [1] and migrate(db) == []
        with world.open() as service:
            service.index.register_model()
        yield world
        admin.execute(f"DROP DATABASE {name} WITH (FORCE)")


def identity(name):
    return str(uuid5(NAMESPACE_URL, name))


OTHER_WORDS = "Perrita café mediana perdida, tiene un collar rojo, parque La Carolina."


def test_a_lost_post_that_repeats_a_native_report_adds_a_source_and_not_a_report(world):
    world.report("native")
    result = world.assess(post("copy"))
    assert result["result"] == "EXACT_DUPLICATE" and result["duplicateOf"] == {"kind": "NATIVE", "id": identity("native")}
    assert (result["recommendation"], result["eligibleAction"], result["reasons"]) == ("REVIEW", "ADD_SOURCE", ["policy_disabled"])
    world.policy = Policy(enabled=True)
    again = world.assess(post("copy-2", days=1))
    assert again["recommendation"] == "ADD_SOURCE" and len({source["url"] for source in again["sources"]}) == 4  # both posts and their shares


def test_the_photo_confirms_it_with_other_words(world):
    world.photos.contents["20000000-0000-4000-8000-000000000001"] = picture("dog")
    world.report("native", image_ids=["20000000-0000-4000-8000-000000000001"])
    result = world.assess(post("photo", OTHER_WORDS, picture_name="dog~", images=world.images))
    assert result["result"] == "EXACT_DUPLICATE" and result["matches"][0]["signals"]["image"] == "NEAR"


def test_a_similar_meaning_is_only_probable(world):
    world.report("native")
    result = world.assess(post("similar", OTHER_WORDS))
    assert (result["result"], result["duplicateOf"], result["eligibleAction"]) == ("PROBABLE_DUPLICATE", None, "REVIEW")
    assert world.rows("SELECT canonical_id FROM dedup.item WHERE kind = 'EXTERNAL'") == [(None,)]


@pytest.mark.parametrize("type_", ["FOUND", "SIGHTED"])
def test_a_found_or_seen_animal_stays_as_its_own_case(world, type_):
    world.report("native")
    world.policy = Policy(enabled=True)
    result = world.assess(post("seen", OTHER_WORDS, type=type_))
    assert (result["result"], result["recommendation"], result["duplicateOf"]) == ("RELATED", "PUBLISH", None)
    assert result["matches"][0]["id"] == identity("native")


def test_a_new_case(world):
    world.report("native")
    result = world.assess(post("cat", "Gato negro muy pequeño perdido en Tumbaco.", species="CAT", colors=["negro"], location="Tumbaco"))
    assert result["result"] == "NEW" and result["location"] == {"latitude": -0.213, "longitude": -78.4} and result["matches"] == []


def test_a_post_is_compared_with_imported_posts_too(world):
    first = world.assess(post("one"))
    second = world.assess(post("two", days=1))
    third = world.assess(post("three", days=2))
    assert first["result"] == "NEW" and second["duplicateOf"] == third["duplicateOf"] == {"kind": "EXTERNAL", "id": identity("one")}


def test_a_message_twice_gives_one_assessment(world):
    first = world.assess(post("one"))
    calls = world.embedder.calls
    assert world.assess(post("one"))["revision"] == first["revision"] == 1 and world.embedder.calls == calls
    assert world.rows("SELECT count(*) FROM dedup.assessment") == [(1,)]


def test_equal_posts_at_the_same_time_give_one_new_case(world):
    errors = []

    def work(name):
        try:
            world.assess(post(name))
        except Exception as error:
            errors.append(error)
    threads = [threading.Thread(target=work, args=(f"p{number % 6}",)) for number in range(12)]
    [thread.start() for thread in threads], [thread.join() for thread in threads]
    assert not errors
    assert sorted(world.rows("SELECT result, count(*) FROM dedup.assessment GROUP BY result")) == [("EXACT_DUPLICATE", 5), ("NEW", 1)]


def test_a_report_that_arrives_later_warns_about_the_imported_post(world):
    assert world.assess(post("one"))["result"] == "NEW"
    assert world.assess(post("other", "Loro verde perdido.", species="OTHER"))["result"] == "NEW"
    world.report("native")
    with world.open() as service:
        event = service.index.last_event(UUID(identity("one")))
        ASSESSED.validate(event)
        assert service.index.last_event(UUID(identity("other")))["payload"]["revision"] == 1
    result = event["payload"]
    assert (result["revision"], result["result"], result["recommendation"]) == (2, "PROBABLE_DUPLICATE", "REVIEW")
    assert "native_report_arrived" in result["reasons"] and result["matches"][0]["id"] == identity("native")
    world.report("native", 1, "ReportUpdated")
    assert world.rows("SELECT max(revision) FROM dedup.assessment") == [(2,)]  # one warning is enough


def test_the_reports_follow_their_version(world):
    assert world.report("native", 2) and not world.report("native", 1) and not world.report("native", 2, "ReportSnapshot")
    assert world.report("native", 3, "ReportClosed", "CLOSED") and not world.report("native", 2)
    text, latitude, active = world.rows("SELECT text, latitude, active FROM dedup.item")[0]
    assert (text, latitude, active) == ("", None, False)
    result = world.assess(post("late"))
    assert (result["result"], result["duplicateOf"]) == ("PROBABLE_DUPLICATE", None)  # the case is closed: a person decides


def test_a_newer_version_that_arrives_during_the_slow_work_wins(world):
    def read(*_):
        world.photos.read = lambda *_: None
        assert world.report("native", 2, "ReportClosed", "CLOSED")
    world.photos.read = read
    assert not world.report("native", 1, "ReportUpdated", image_ids=["20000000-0000-4000-8000-000000000001"])
    assert world.rows("SELECT version, active FROM dedup.item") == [(2, False)]


def test_a_repeated_copy_is_not_added_to_a_report_that_closed(world):
    world.report("native")
    assert world.assess(post("one"))["duplicateOf"]["kind"] == "NATIVE"
    world.report("native", 1, "ReportClosed", "CLOSED")
    world.policy = Policy(enabled=True)
    result = world.assess(post("two", days=1))
    assert (result["result"], result["duplicateOf"], result["recommendation"]) == ("PROBABLE_DUPLICATE", None, "REVIEW")
    assert "contradictory_evidence" in result["reasons"] and all("status" in match["conflicts"] for match in result["matches"])


def test_a_removed_report_leaves_nothing_to_compare(world):
    world.report("native")
    world.report("native", 1, "ReportClosed", "REMOVED")
    assert world.rows("SELECT (SELECT count(*) FROM dedup.item_embedding), text_hash, colors FROM dedup.item") == [(0, None, [])]
    assert world.assess(post("copy"))["result"] == "NEW"
    with world.open() as service:
        assert service.index.forget(NOW - timedelta(days=9000)) == 0 and service.index.forget(NOW + timedelta(days=9000)) == 1


def test_a_picture_that_many_cases_use_is_not_evidence(world):
    for number, (place, animal) in enumerate((("Tumbaco", "CAT"), ("Quitumbe", "OTHER"), ("Cuenca", "CAT"))):
        world.assess(post(f"template-{number}", f"Aviso {number} {place} {animal}", picture_name="template", images=world.images,
                          species=animal, location=place, sex=None, colors=None))
    result = world.assess(post("dog", "Perro blanco en Calderón", picture_name="template", images=world.images, location="Calderon"))
    assert result["result"] == "NEW"


def test_a_missing_picture_is_said(world):
    result = world.assess(post("no-picture", picture_name="lost"))
    assert "image_not_compared" in result["reasons"]


def test_a_new_model_is_built_aside_and_never_mixed(world):
    world.report("native")
    world.assess(post("one"))
    old, new = world.embedder, Embedder("test:words:2")
    with connect(world.dsn) as db:
        index = Index(db, new.name, new.dimensions)
        index.register_model()
        assert not index.activate_model()
        world.embedder = new
        with pytest.raises(TransientFailure, match="another_embedding_model"):
            world.assess(post("two"))
        for row in index.missing_embeddings(10):
            index.fill_embedding(*row, new.embed(row[2]))
        assert index.activate_model()
    assert world.assess(post("two"))["versions"]["embeddingModel"] == "test:words:2"
    world.embedder = old
    with pytest.raises(TransientFailure, match="another_embedding_model"):
        world.assess(post("three"))


def test_the_http_api_of_supabase_sees_nothing(world):
    with connect(world.direct) as db:
        for role in ("anon", "authenticated"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute(f"SET LOCAL ROLE {role}")
                db.execute("SELECT * FROM dedup.item")
        assert db.execute("SELECT count(*) FROM pg_tables WHERE schemaname = 'dedup' AND tablename <> 'schema_history' AND NOT rowsecurity").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'").fetchone() == (0,)


def test_the_handler_retries_and_publishes_once(world):
    down = PostHandler(world.open, Publisher(TransientFailure("broker_down")))
    body = enriched_event(post("one"))
    assert down.handle(body) == Retry("broker_down", 10) and down.handle(body, 5) == DeadLetter("broker_down after 5 attempts")
    publisher = Publisher()
    handler = PostHandler(world.open, publisher)
    assert handler.handle(body, 2) == Done("duplicate_message") and handler.handle(body) == Done("duplicate_message")
    assert len(publisher.events) == 1 and handler.handle(b"no").reason == "invalid_message not_json"
    world.images.failure = RuntimeError("Ana Perez 0991234567")
    assert handler.handle(enriched_event(post("two", picture_name="x"))) == Retry("unexpected_RuntimeError", 10)


def test_the_api_reads_the_last_revision(world, monkeypatch):
    from fastapi.testclient import TestClient

    from dedup.api import administrator, app
    monkeypatch.setenv("DATABASE_URL", world.dsn)
    world.assess(post("one"))
    world.report("native")
    app.dependency_overrides[administrator] = lambda: None
    try:
        client = TestClient(app)
        page = client.get("/api/deduplication/assessments", params={"recommendation": "REVIEW", "result": "PROBABLE_DUPLICATE"}).json()
        assert page["total"] == 1 and page["items"][0]["revision"] == 2
        assert client.get("/api/deduplication/assessments", params={"result": "NEW"}).json()["total"] == 0
        assert client.get(f"/api/deduplication/assessments/{identity('one')}").json()["revision"] == 2
        assert client.get(f"/api/deduplication/assessments/{uuid4()}").status_code == 404 and client.get("/health/ready").status_code == 200
    finally:
        app.dependency_overrides.clear()


def test_from_queue_to_queue(world):
    connection = pika.BlockingConnection(pika.URLParameters(RABBIT))
    channel, prefix = connection.channel(), f"test-{uuid4().hex}"
    declare(channel, prefix)
    body = enriched_event(post("one"))
    for message in (body, body, b"broken"):
        channel.basic_publish(prefix, "work", message)
    publisher, worker = RabbitPublisher(RABBIT, (prefix, "assessed")), RabbitWorker(RABBIT, f"{prefix}.work", (prefix, "retry"), (prefix, "dead"))
    worker.run(PostHandler(world.open, publisher), idle=1)
    worker.close(), publisher.close()
    _, properties, sent = channel.basic_get(f"{prefix}.assessed", auto_ack=True)
    assert properties.message_id == json.loads(sent)["eventId"] and channel.basic_get(f"{prefix}.assessed")[0] is None
    _, properties, dead = channel.basic_get(f"{prefix}.dead", auto_ack=True)
    assert dead == b"broken" and properties.headers["x-failure-reason"] == "invalid_message not_json"
    for name in ("work", "retry", "dead", "assessed"):
        channel.queue_delete(f"{prefix}.{name}")
    channel.exchange_delete(prefix)
    connection.close()


def test_a_failed_message_keeps_its_identity(world):
    connection = pika.BlockingConnection(pika.URLParameters(RABBIT))
    channel, prefix = connection.channel(), f"test-{uuid4().hex}"
    declare(channel, prefix)
    sent = pika.BasicProperties(message_id="m-1", correlation_id="c-1", type="post.enriched", headers={"idempotency-key": "k-1"})
    channel.basic_publish(prefix, "work", enriched_event(post("one")), sent)
    worker = RabbitWorker(RABBIT, f"{prefix}.work", (prefix, "retry"), (prefix, "dead"))
    worker.run(PostHandler(world.open, Publisher(TransientFailure("broker_down")), max_attempts=2, first_delay=0.2), idle=2)
    worker.close()
    _, dead, _ = channel.basic_get(f"{prefix}.dead", auto_ack=True)
    assert (dead.message_id, dead.correlation_id, dead.type, dead.headers["idempotency-key"], dead.headers["x-attempt"]) == (
        "m-1", "c-1", "post.enriched", "k-1", 2)
    assert "x-death" not in dead.headers
    for name in ("work", "retry", "dead", "assessed"):
        channel.queue_delete(f"{prefix}.{name}")
    channel.exchange_delete(prefix)
    connection.close()


def test_the_first_index_and_the_changes_come_from_kafka(world):
    topic, admin = f"test-{uuid4().hex}", AdminClient({"bootstrap.servers": KAFKA})
    admin.create_topics([NewTopic(topic, 1, 1)])[topic].result(10)
    producer = Producer({"bootstrap.servers": KAFKA})

    def send(*events):
        for event in events:
            producer.produce(topic, event)
        producer.flush(10)

    def follow():
        follower = ReportFollower({"bootstrap.servers": KAFKA, "group.id": topic}, topic, world.open, publisher, max_wait=0)
        follower.run(until_idle=2)
        follower.close()
    publisher = Publisher()
    world.assess(post("one"))
    send(report_event("old", 5, "ReportSnapshot"), b'{"eventType": "ReportCreated", "payload": {"reportId": "v1"}}', b"broken", report_event("native"))
    world.photos.failure = None
    follow()
    assert sorted(world.rows("SELECT ref_id::text, version FROM dedup.item WHERE kind = 'NATIVE'")) == sorted([(identity("old"), 5), (identity("native"), 0)])
    assert world.rows("SELECT position, reason FROM dedup.rejected_event") == [(2, "invalid_message not_json")]
    assert {event["payload"]["revision"] for event in publisher.events} == {1, 2, 3}

    # A failure keeps the order: the event is read again until it works.
    failures = [TransientFailure("reports_503")] * 2
    read = world.photos.read
    world.photos.read = lambda *reference: (_ for _ in ()).throw(failures.pop()) if failures else read(*reference)
    send(report_event("native", 1, "ReportUpdated", image_ids=["20000000-0000-4000-8000-000000000001"]), report_event("native", 2, "ReportClosed", "CLOSED"))
    follow()
    assert not failures and world.rows("SELECT version, active FROM dedup.item WHERE ref_id = %s", identity("native")) == [(2, False)]
    admin.delete_topics([topic])[topic].result(10)


def test_the_labelled_cases_in_the_database_give_the_same_result_as_in_the_evaluation(world):
    from dedup.evaluate import Cases
    cases = Cases(CASES, world.embedder)
    with world.open() as service:
        with service.index.exclusive():
            for known in cases.known:
                service.index.put(known, world.embedder.embed(known.text))
        from dedup.matching import Rules, decide
        for row in cases.rows:
            item = cases.posts[row["id"]]
            stored, expected = decide(service._matches(item, world.embedder.embed(item.text))), cases.verdict(row, Rules())
            assert (stored.result, stored.canonical, len(stored.matches)) == (expected.result, expected.canonical, len(expected.matches)), row["id"]


def test_pending_events_are_sent_by_the_next_work(world):
    world.assess(post("one"))
    publisher = Publisher()
    with world.open() as service:
        assert publish_pending(service.index, publisher) == 1 and publish_pending(service.index, publisher) == 0
    assert world.rows("SELECT count(*) FROM dedup.assessment WHERE published_at IS NULL") == [(0,)]
