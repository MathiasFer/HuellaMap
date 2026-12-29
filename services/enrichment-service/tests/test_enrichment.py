import json

import pytest

from enrichment.application import Limits
from enrichment.domain import Animal, Attributed, EnrichedPost, Source
from enrichment.ports import PermanentFailure, TransientFailure
from support import POSTS, Provider, Reports, World, body, event, fixture_event

GOOD = POSTS[1]["textReply"]
DOG = {**dict.fromkeys(Animal.model_fields), "relevant": True,
       "species": {"value": "DOG", "confidence": 0.9, "evidence": "Perro"}}


def process(row):
    return World(Provider([row["textReply"]], [row["imageReply"]])).send(fixture_event(row))


@pytest.mark.parametrize("row", POSTS, ids=lambda row: row["name"])
def test_each_fixture(row):
    world = process(row)
    if row["outcome"] == "dead_letter":
        assert len(world.queue.dead_letters) == 1
        assert not world.posts.posts and not world.reports.calls  # an invalid answer leaves nothing
        return
    assert world.queue.done == [row["outcome"]]
    [post] = world.posts.posts.values()
    if row["outcome"] == "not_relevant":
        assert post.animal is None and not world.reports.calls
        return
    animal = post.animal.model_dump(mode="json")
    assert {name: animal[name]["value"] for name in row["expected"]} == row["expected"]


def test_at_least_ninety_percent_of_twenty_posts_give_a_valid_record():
    assert len(POSTS) == 20
    records = [post for row in POSTS for post in process(row).posts.posts.values()]
    for post in records:
        assert EnrichedPost.model_validate_json(post.model_dump_json()) == post
    assert len(records) / len(POSTS) >= 0.9


def test_every_delivered_field_has_provenance_and_confidence():
    for row in POSTS:
        for _, post in process(row).reports.reports.values():
            record = post.model_dump(mode="json")
            assert set(record["animal"]) == {"type", "species", "sex", "size", "colors", "ageRange", "location"}
            for field in (*record["animal"].values(), record["sourceUrl"], record["postedAt"]):
                assert set(field) == {"value", "source", "confidence"}
                assert (field["value"] is None) == (field["source"] == "NONE")
                assert field["confidence"] == 0 if field["value"] is None else 0 <= field["confidence"] <= 1


@pytest.mark.parametrize("field", [
    {"value": None, "source": "AI", "confidence": 0}, {"value": None, "source": "NONE", "confidence": 0.5},
    {"value": "x", "source": "NONE", "confidence": 0}, {"value": "x", "source": "AI", "confidence": 1.1},
    {"value": "x", "source": "AI"}])
def test_a_field_without_coherent_provenance_is_rejected(field):
    with pytest.raises(ValueError):
        Attributed[str].model_validate(field)


def test_the_record_does_not_keep_the_text_of_the_post():
    row = POSTS[0]
    [post] = process(row).posts.posts.values()
    assert row["text"] not in post.model_dump_json() and "evidence" not in post.model_dump_json()


def test_the_same_message_twice_gives_one_record_and_one_delivery():
    message = event("twice")
    world = World(Provider([DOG])).send(message, message)
    assert world.queue.done == ["delivered", "duplicate"]
    assert (len(world.posts.posts), len(world.reports.calls), world.provider.calls) == (1, 1, ["text"])


def test_an_irrelevant_post_is_not_analysed_twice():
    message = event("bicycle", "Vendo bicicleta.")
    world = World(Provider([{**DOG, "relevant": False, "species": None}])).send(message, message)
    assert world.queue.done == ["not_relevant", "duplicate"] and world.provider.calls == ["text"]


def test_an_irrelevant_text_does_not_pay_for_the_photo():
    world = World(Provider([{**DOG, "relevant": False}])).send(event("bicycle", "Vendo bicicleta.", photo=True))
    assert world.provider.calls == ["text"]


@pytest.mark.parametrize("failure", [TransientFailure("timeout"), TransientFailure("429"), "not json", "{}",
                                     json.dumps({**DOG, "extra": 1}), json.dumps({**DOG, "relevant": "yes"})])
def test_a_provider_that_always_fails_ends_in_the_dead_letter_queue(failure):
    world = World(Provider([failure])).send(event("fails"))
    assert world.queue.delays == [10, 20, 40, 80]
    [(_, reason)] = world.queue.dead_letters
    assert reason.endswith("after 5 attempts")
    assert len(world.provider.calls) == 5 and not world.posts.posts and not world.reports.calls


def test_a_provider_that_recovers_delivers_once():
    world = World(Provider([TransientFailure("timeout"), "not json", DOG])).send(event("recovers"))
    assert world.queue.done == ["delivered"] and len(world.reports.calls) == 1


def test_the_wait_of_the_provider_is_respected_up_to_a_maximum():
    world = World(Provider([TransientFailure("429", 60), TransientFailure("429", 99999), DOG])).send(event("throttled"))
    assert world.queue.delays == [60, 900]


def test_a_permanent_rejection_is_not_retried():
    world = World(Provider([PermanentFailure("provider_rejected")])).send(event("rejected"))
    assert world.queue.delays == [] and world.queue.dead_letters[0][1] == "provider_rejected"


def test_a_failed_delivery_does_not_pay_for_the_model_again():
    world = World(Provider([DOG]), Reports([TransientFailure("503"), TransientFailure("503")])).send(event("slow reports"))
    assert world.queue.done == ["delivered"] and world.provider.calls == ["text"]


def test_a_timeout_after_reports_saved_gives_one_report():
    lost = TransientFailure("timeout")
    lost.after_saving = True
    world = World(Provider([DOG]), Reports([lost])).send(event("lost answer"))
    assert world.queue.done == ["delivered"]
    assert len(world.reports.calls) == 2 and len(set(world.reports.calls)) == 1 and len(world.reports.reports) == 1


def test_the_daily_limit_waits_for_the_next_day_without_using_attempts():
    world = World(Provider([DOG]), limits=Limits(daily_calls=1)).send(event("first"), event("second"))
    assert world.queue.done == ["delivered"] and not world.queue.dead_letters
    [(message, reason, delay)] = world.queue.waiting
    assert (reason, delay) == ("daily_limit", 2 * 3600)
    world.clock.advance(delay)
    world.send(message)
    assert world.queue.done == ["delivered", "delivered"]


def test_an_image_that_changed_is_rejected_before_the_model():
    world = World(Provider([DOG]))
    world.images.content = b"another photo"
    world.send(event("changed", photo=True))
    assert world.queue.dead_letters[0][1] == "image_differs_from_message" and not world.provider.calls


@pytest.mark.parametrize("contact", ["Llamar al 0991234567", "Llamar al 099 123 4567", "+593 99 123 4567", "02-2345-678 ext",
                                     "ana@example.org", "https://example.org/u/1", "wa.me/593991234567"])
def test_contact_data_never_reaches_the_model_nor_the_reason(contact):
    world = World(Provider([DOG])).send(event("contact", f"Perro perdido. {contact}"))
    assert world.queue.dead_letters[0][1] == "contact_data_in_text"
    assert not world.provider.calls and not world.posts.posts


def test_the_reason_of_an_invalid_message_does_not_repeat_its_content():
    message = event("private")
    message["payload"]["Ana Perez"] = "0991234567"
    message["payload"]["source"] = "Ana Perez"
    [(_, reason)] = World(Provider([DOG])).send(message).queue.dead_letters
    assert reason.startswith("invalid_message") and "Ana" not in reason and "099" not in reason


@pytest.mark.parametrize("raw", [b"", b"[]", b"\xff", body({})])
def test_a_message_that_is_not_an_event_is_rejected(raw):
    assert World(Provider([DOG])).send(raw).queue.dead_letters[0][1].startswith("invalid_message")
