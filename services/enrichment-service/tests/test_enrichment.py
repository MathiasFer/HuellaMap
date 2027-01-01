import json

import pytest

from enrichment.application import Limits
from enrichment.domain import Animal, Attributed, EnrichedPost, Status
from enrichment.extraction import text_hash
from enrichment.ports import PermanentFailure, TransientFailure
from support import POSTS, Provider, Publisher, World, body, event, fixture_event

GOOD = POSTS[1]["textReply"]
DOG = {**dict.fromkeys(Animal.model_fields), "relevant": True, "relevanceConfidence": 0.95,
       "type": {"value": "LOST", "confidence": 0.9, "evidence": "perdido"},
       "species": {"value": "DOG", "confidence": 0.9, "evidence": "Perro"}}


def process(row):
    return World(Provider([row["textReply"]], [row["imageReply"]])).send(fixture_event(row))


@pytest.mark.parametrize("row", POSTS, ids=lambda row: row["name"])
def test_each_fixture(row):
    world = process(row)
    if row["outcome"] == "dead_letter":
        assert len(world.queue.dead_letters) == 1
        assert not world.posts.posts and not world.publisher.calls  # an invalid answer leaves nothing
        return
    assert world.queue.done == [row["outcome"]]
    [post] = world.posts.posts.values()
    if row["outcome"] == "irrelevant":
        assert post.animal is None and not world.publisher.calls
        return
    animal = post.animal.model_dump(mode="json")
    assert {name: animal[name]["value"] for name in row["expected"]} == row["expected"]


def test_at_least_ninety_percent_of_twenty_posts_give_a_valid_record():
    assert len(POSTS) == 20
    records = [post for row in POSTS for post in process(row).posts.posts.values()]
    for post in records:
        assert EnrichedPost.model_validate_json(post.model_dump_json()) == post
    assert len(records) / len(POSTS) >= 0.9


def test_every_published_field_has_provenance_confidence_and_evidence():
    for row in POSTS:
        for sent in process(row).publisher.events.values():
            animal = sent["payload"]["animal"]
            assert set(animal) == {"type", "species", "sex", "size", "colors", "ageRange", "location", "description"}
            for field in animal.values():
                assert set(field) == {"value", "source", "confidence", "evidence"}
                if field["value"] is None:
                    assert (field["source"], field["confidence"], field["evidence"]) == ("NONE", 0, None)
                else:
                    assert field["source"] == "AI" and 0 <= field["confidence"] <= 1
                    assert field["evidence"]["kind"] == "IMAGE" or field["evidence"]["quote"].casefold() in row["text"].casefold()


@pytest.mark.parametrize("field", [
    {"value": None, "source": "AI", "confidence": 0}, {"value": None, "source": "NONE", "confidence": 0.5},
    {"value": "x", "source": "NONE", "confidence": 0}, {"value": "x", "source": "AI", "confidence": 1.1},
    {"value": "x", "source": "AI"},
    {"value": "x", "source": "AI", "confidence": 1}, {"value": "x", "source": "SOURCE", "confidence": 1, "evidence": {"kind": "IMAGE"}},
    {"value": "x", "source": "AI", "confidence": 1, "evidence": {"kind": "TEXT"}}])
def test_a_field_without_coherent_provenance_is_rejected(field):
    with pytest.raises(ValueError):
        Attributed[str].model_validate(field)


def test_the_record_keeps_the_quotes_and_not_the_whole_text():
    row = POSTS[0]
    [post] = process(row).posts.posts.values()
    assert row["text"] not in post.model_dump_json() and post.animal.species.evidence.quote == "perrita"


def reviewed(**changes):
    photo = changes.pop("photo", None)
    world = World(Provider([DOG | changes], [photo])).send(event("doubt", photo=photo is not None))
    [post] = world.posts.posts.values()
    return post, world


def test_a_clear_post_is_ready():
    post, _ = reviewed()
    assert (post.status, post.reviewReasons) == (Status.READY, ())


CAT_PHOTO = {"animalPresent": True, "species": {"value": "CAT", "confidence": 0.9}, "size": None, "colors": None}


@pytest.mark.parametrize("changes, reasons", [
    ({"type": None}, ["unknown_type"]), ({"species": None}, ["unknown_species"]),
    ({"type": DOG["type"] | {"confidence": 0.69}}, ["uncertain_type"]), ({"species": DOG["species"] | {"confidence": 0.1}}, ["uncertain_species"]),
    ({"type": DOG["type"] | {"evidence": "nobody wrote this"}}, ["unknown_type"]),
    # The real model answers this for posts that start with the emoji. Only that field is lost, not the post.
    ({"species": DOG["species"] | {"evidence": "🐶"}}, ["unknown_species"]), ({"relevanceConfidence": 0.5}, ["uncertain_relevance"]),
    ({"relevant": False, "relevanceConfidence": 0.5}, ["uncertain_relevance"]), ({"photo": CAT_PHOTO}, ["species_conflict", "unknown_species"])],
    ids=str)
def test_a_doubt_goes_to_review_with_its_reason(changes, reasons):
    post, world = reviewed(**changes)
    assert post.status is Status.NEEDS_REVIEW and list(post.reviewReasons) == reasons
    assert len(world.publisher.events) == 1


def test_a_photo_without_text_nor_animal_is_not_rejected():
    photo = {"animalPresent": False, "species": None, "size": None, "colors": None}
    [post] = World(Provider([], [photo])).send(event("only photo", "", photo=True)).posts.posts.values()
    assert post.status is Status.NEEDS_REVIEW and post.reviewReasons == ("uncertain_relevance", "unknown_type", "unknown_species")


def test_the_hash_finds_the_same_text_and_ignores_short_ones():
    one = "Se perdió mi perrita café cerca del parque La Carolina. [TELEFONO_ELIMINADO]"
    assert text_hash(one) == text_hash("SE PERDIO mi perrita cafe, cerca del parque La Carolina!! [NOMBRE_ELIMINADO]") is not None
    assert text_hash(one) != text_hash(one.replace("Carolina", "Floresta")) and text_hash("Perro perdido. " + "[TELEFONO_ELIMINADO]" * 5) is None


def test_a_cut_text_goes_to_review():
    message = event("long")
    message["payload"]["textTruncated"] = True
    [post] = World(Provider([DOG])).send(message).posts.posts.values()
    assert post.reviewReasons == ("text_truncated",)


def test_a_clear_irrelevant_post_keeps_no_animal_and_goes_nowhere():
    post, world = reviewed(relevant=False)
    assert post.status is Status.IRRELEVANT and post.animal is None and not world.publisher.calls


@pytest.mark.parametrize("description, kept", [
    ("Perro perdido.", True), ("Un perro está perdido. Se busca.", True), ("Perro perdido en Quito.", False), ("Perro de 3 años.", False),
    ("Perro de [NOMBRE_ELIMINADO].", False)])
def test_a_description_cannot_add_facts(description, kept):
    post, _ = reviewed(description={"value": description, "confidence": 0.9, "evidence": "Perro perdido"})
    assert (post.animal.description.value == description) is kept


def test_the_same_content_in_other_posts_does_not_pay_again():
    photo = {"animalPresent": True, "species": None, "size": None, "colors": {"value": ["negro"], "confidence": 0.8}}
    world = World(Provider([DOG], [photo]), limits=Limits(daily_calls=2))
    world.send(event("one", photo=True), event("two", "Perro   perdido.", photo=True), event("three", photo=True))
    assert world.queue.done == ["published"] * 3 and world.provider.calls == ["text", "image"]
    assert len(world.posts.posts) == len(world.publisher.events) == 3


def test_another_text_or_model_is_analysed_again():
    world = World(Provider([DOG])).send(event("one"), event("two", "Perro perdido ayer."))
    world.provider.name = "mock-model-2"
    world.send(event("three"))
    assert world.provider.calls == ["text"] * 3


def test_an_invalid_answer_is_never_reused():
    world = World(Provider(["not json", DOG])).send(event("one"))
    assert world.queue.done == ["published"] and list(world.posts.analyses.values()) == [json.dumps(DOG)]


def test_an_unexpected_error_is_retried_without_showing_the_content():
    world = World(Provider([RuntimeError("Ana Perez 0991234567")])).send(event("bug"))
    assert world.queue.dead_letters[0][1] == "unexpected_RuntimeError after 5 attempts"


def test_the_same_message_twice_gives_one_record_and_one_event():
    message = event("twice")
    world = World(Provider([DOG])).send(message, message)
    assert world.queue.done == ["published", "duplicate"]
    assert (len(world.posts.posts), len(world.publisher.calls), world.provider.calls) == (1, 1, ["text"])


def test_an_irrelevant_post_is_not_analysed_twice():
    message = event("bicycle", "Vendo bicicleta.")
    world = World(Provider([{**DOG, "relevant": False, "species": None, "type": None}])).send(message, message)
    assert world.queue.done == ["irrelevant", "duplicate"] and world.provider.calls == ["text"]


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
    assert len(world.provider.calls) == 5 and not world.posts.posts and not world.publisher.calls


def test_a_provider_that_recovers_delivers_once():
    world = World(Provider([TransientFailure("timeout"), "not json", DOG])).send(event("recovers"))
    assert world.queue.done == ["published"] and len(world.publisher.calls) == 1


def test_the_wait_of_the_provider_is_respected_up_to_a_maximum():
    world = World(Provider([TransientFailure("429", 60), TransientFailure("429", 99999), DOG])).send(event("throttled"))
    assert world.queue.delays == [60, 900]


def test_a_permanent_rejection_is_not_retried():
    world = World(Provider([PermanentFailure("provider_rejected")])).send(event("rejected"))
    assert world.queue.delays == [] and world.queue.dead_letters[0][1] == "provider_rejected"


def test_a_failed_publication_does_not_pay_for_the_model_again():
    world = World(Provider([DOG]), Publisher([TransientFailure("503"), TransientFailure("503")])).send(event("slow reports"))
    assert world.queue.done == ["published"] and world.provider.calls == ["text"]


def test_a_timeout_after_the_broker_saved_gives_one_event():
    lost = TransientFailure("timeout")
    lost.after_saving = True
    world = World(Provider([DOG]), Publisher([lost])).send(event("lost answer"))
    assert world.queue.done == ["published"]
    assert len(world.publisher.calls) == 2 and len(set(world.publisher.calls)) == 1 and len(world.publisher.events) == 1


def test_the_daily_limit_waits_for_the_next_day_without_using_attempts():
    world = World(Provider([DOG]), limits=Limits(daily_calls=1)).send(event("first"), event("second", "Perro perdido ayer."))
    assert world.queue.done == ["published"] and not world.queue.dead_letters
    [(message, reason, delay)] = world.queue.waiting
    assert (reason, delay) == ("daily_limit", 2 * 3600)
    world.clock.advance(delay)
    world.send(message)
    assert world.queue.done == ["published", "published"]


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
