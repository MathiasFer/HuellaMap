import json
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest

from dedup import contracts
from dedup.domain import Band, ImageHash, Item, Kind, Result, colors, kilometers, size, text_hash
from dedup.evaluate import picture
from dedup.image_hashes import hashes
from dedup.matching import Rules, compare, confirm_root, decide
from dedup.policy import Action, Policy, recommend
from dedup.ports import PermanentFailure
from support import NOW, ROOT, TEXT, enriched_event, post, report_event

REPORT = Item(Kind.NATIVE, uuid4(), "LOST", "DOG", "FEMALE", "2", frozenset({"cafe"}), NOW, None, -0.18, -78.48, TEXT, text_hash(TEXT))
POST = replace(REPORT, kind=Kind.EXTERNAL, ref_id=uuid4(), text_hash=None)
PHOTO = ImageHash("a" * 64, 0b1111, 0b1111)


def found(new=POST, other=REPORT, similarity=0.8, **changes):
    match = compare(replace(new, **changes), other, similarity)
    return match and (match.result, match.band)


EXACT, STRONG, WEAK = ((Result.EXACT_DUPLICATE, Band.STRONG), (Result.PROBABLE_DUPLICATE, Band.STRONG), (Result.PROBABLE_DUPLICATE, Band.WEAK))


def test_a_similar_meaning_never_confirms_a_duplicate():
    assert found(similarity=1.0) == STRONG


def test_the_same_text_or_photo_confirms_it():
    assert found(text_hash=REPORT.text_hash) == EXACT
    assert found(images=(PHOTO,), other=replace(REPORT, images=(PHOTO,)), similarity=None) == EXACT


def test_a_photo_that_looks_the_same_needs_the_support_of_the_text():
    close, far = ImageHash("b" * 64, 0b1100, 0b1111), ImageHash("b" * 64, 0b1111, (1 << 20) - 1)
    report = replace(REPORT, images=(PHOTO,))
    assert found(images=(close,), other=report, similarity=0.6) == EXACT
    assert found(images=(close,), other=report, similarity=0.2) == found(images=(close,), other=report, similarity=None) == STRONG
    assert found(images=(far,), other=report, similarity=0.1) is None
    assert found(images=(ImageHash("c" * 64, None, None),), other=report, similarity=0.1) is None


@pytest.mark.parametrize("changes", [{"species": "CAT"}, {"sex": "MALE"}, {"colors": frozenset({"negro"})}, {"latitude": -2.1, "longitude": -79.9},
                                     {"happened_at": NOW + timedelta(days=61)}, {"type": None}], ids=str)
def test_a_contradiction_stops_the_confirmation(changes):
    assert found(text_hash=REPORT.text_hash, **changes) == STRONG


BOTH = replace(REPORT, images=(PHOTO,))
SAME = {"text_hash": REPORT.text_hash, "images": (PHOTO,)}


@pytest.mark.parametrize("changes, against", [
    ({"type": "FOUND"}, "type"), ({"happened_at": NOW + timedelta(days=31)}, "date"), ({"happened_at": NOW - timedelta(days=31)}, "date"),
    ({"latitude": -0.40}, "distance"), ({"text": TEXT + " Ya apareció, gracias a todos."}, "status"),
    ({"text": "Mi perrita se volvió a perder, por favor ayuda."}, "incident")], ids=str)
def test_the_same_text_and_photo_do_not_confirm_against_a_contradiction(changes, against):
    match = compare(replace(POST, **SAME, **changes), BOTH, 1.0)
    assert against in match.conflicts and match.result is (Result.RELATED if against == "type" else Result.PROBABLE_DUPLICATE)
    assert decide([match]).canonical is None


def test_a_sighting_on_another_day_is_another_sighting():
    seen = replace(BOTH, type="SIGHTED")
    assert found(type="SIGHTED", **SAME, other=seen) == EXACT
    assert found(type="SIGHTED", **SAME, other=seen, happened_at=NOW + timedelta(days=4)) == STRONG


def test_one_piece_of_evidence_needs_a_known_place():
    nowhere = {"latitude": None, "longitude": None}
    assert found(text_hash=REPORT.text_hash, **nowhere) == STRONG and found(images=(PHOTO,), other=BOTH, **nowhere) == STRONG
    assert found(**SAME, other=BOTH, **nowhere) == EXACT
    named = replace(REPORT, place="La Carolina", **nowhere)
    assert found(text_hash=REPORT.text_hash, place="la carolina", other=named, **nowhere) == EXACT
    assert found(text_hash=REPORT.text_hash, place="Cumbayá", other=named, **nowhere) == STRONG


def test_the_same_evidence_in_a_case_that_ended_leaves_the_decision_to_a_person():
    imported = replace(REPORT, kind=Kind.EXTERNAL, ref_id=uuid4())
    new = replace(POST, text_hash=REPORT.text_hash)
    result = decide([compare(new, imported, 0.9), compare(new, replace(REPORT, active=False), 0.9)])
    assert result.result is Result.PROBABLE_DUPLICATE and result.canonical is None


def test_the_report_behind_an_imported_post_must_agree_too():
    match = compare(replace(POST, text_hash=REPORT.text_hash), replace(REPORT, kind=Kind.EXTERNAL, ref_id=uuid4()), 0.9)
    assert confirm_root(match, POST, REPORT, Rules()) == match
    for root in (None, replace(REPORT, active=False), replace(REPORT, type="FOUND"), replace(REPORT, happened_at=NOW - timedelta(days=40))):
        assert confirm_root(match, POST, root, Rules()).result is Result.PROBABLE_DUPLICATE


def test_a_closed_report_is_never_confirmed():
    assert found(text_hash=REPORT.text_hash, other=replace(REPORT, active=False)) == STRONG


@pytest.mark.parametrize("changes, result", [
    ({"sex": "MALE"}, WEAK), ({"type": None}, WEAK), ({"species": "CAT"}, None), ({"latitude": -2.1, "longitude": -79.9}, None),
    ({"sex": "MALE", "colors": frozenset({"negro"})}, None), ({"happened_at": NOW + timedelta(days=61)}, None)], ids=str)
def test_similar_meaning_with_doubts(changes, result):
    assert found(**changes) == result


@pytest.mark.parametrize("type_", ["FOUND", "SIGHTED"])
def test_a_found_or_seen_animal_is_related_and_never_a_duplicate(type_):
    assert found(type=type_)[0] is Result.RELATED
    assert found(type=type_, text_hash=REPORT.text_hash, images=(PHOTO,), other=replace(REPORT, images=(PHOTO,)))[0] is Result.RELATED
    assert found(type=type_, happened_at=NOW - timedelta(days=5)) is None  # found before it was lost
    assert found(type=type_, sex="MALE") is None


def test_an_adoption_is_only_related_by_its_photo_or_text():
    assert found(type="ADOPTION") is None and found(type="ADOPTION", text_hash=REPORT.text_hash)[0] is Result.RELATED


def verdict(*matches):
    return decide([compare(POST, other, similarity) if similarity else compare(replace(POST, text_hash=REPORT.text_hash), other, 0.8)
                   for other, similarity in matches])


def test_the_strongest_match_decides_and_a_native_report_wins():
    imported = replace(REPORT, kind=Kind.EXTERNAL, ref_id=uuid4(), happened_at=NOW - timedelta(days=2))
    assert verdict((imported, None), (REPORT, None)).canonical == (Kind.NATIVE, REPORT.ref_id)
    assert verdict((replace(imported, canonical=(Kind.NATIVE, REPORT.ref_id)), None)).canonical == (Kind.NATIVE, REPORT.ref_id)
    assert verdict((imported, None)).canonical == (Kind.EXTERNAL, imported.ref_id) and verdict((REPORT, 0.9)).canonical is None
    assert decide([]).result is Result.NEW


def test_the_score_never_passes_one():
    assert compare(POST, REPORT, 1.0).score == 1.0


def test_two_native_reports_need_a_person():
    result = verdict((REPORT, None), (replace(REPORT, ref_id=uuid4()), None))
    assert result.result is Result.PROBABLE_DUPLICATE and result.canonical is None


NEW = decide([])


def test_nothing_is_automatic_by_default():
    for case in (NEW, verdict((REPORT, None))):
        advice = recommend(case, post("x"), POST, True, Policy())
        assert advice.action is Action.REVIEW and advice.reasons == ("policy_disabled",)
    assert recommend(NEW, post("x"), POST, True, Policy()).eligible is Action.PUBLISH


def test_the_policy_when_enabled():
    policy = Policy(enabled=True)
    assert recommend(NEW, post("x"), POST, True, policy).action is Action.PUBLISH
    assert recommend(verdict((REPORT, None)), post("x"), POST, True, policy).action is Action.ADD_SOURCE
    assert recommend(verdict((REPORT, 0.9)), post("x"), POST, True, policy).reasons == ("suspected_duplicate",)
    assert recommend(NEW, post("x"), replace(POST, latitude=None, longitude=None), True, policy).reasons == ("unknown_location",)
    assert recommend(NEW, post("x"), POST, False, policy).reasons == ("image_not_compared",)
    assert recommend(NEW, post("x", description=None), POST, True, policy).reasons == ("unknown_description",)
    assert recommend(NEW, post("x", reasons=["text_truncated"]), POST, True, policy).reasons == ("enrichment_text_truncated",)
    doubt = post("x")
    doubt["animal"]["type"]["confidence"], doubt["relevance"]["confidence"] = 0.8, 0.8
    assert recommend(NEW, doubt, POST, True, policy).reasons == ("low_confidence", "low_relevance")


def test_contradictions_always_go_to_a_person():
    policy = Policy(enabled=True)
    same_words = decide([compare(replace(POST, type="FOUND", text_hash=REPORT.text_hash), REPORT, 0.9)])
    assert same_words.result is Result.RELATED and recommend(same_words, post("x"), POST, True, policy).reasons == ("contradictory_evidence",)
    same_photo = decide([compare(replace(POST, type="FOUND", images=(PHOTO,)), BOTH, 0.7)])
    assert same_photo.result is Result.RELATED and recommend(same_photo, post("x"), POST, True, policy).action is Action.PUBLISH
    adoption = decide([compare(replace(POST, type="ADOPTION", images=(PHOTO,)), BOTH, 0.7)])
    assert recommend(adoption, post("x"), POST, True, policy).reasons == ("contradictory_evidence",)
    ended = replace(POST, text="Ya apareció, gracias.")
    assert recommend(NEW, post("x"), ended, True, policy).reasons == ("case_may_be_closed",)
    doubt = post("x")
    doubt["animal"]["type"]["confidence"] = 0.5
    assert recommend(verdict((REPORT, None)), doubt, POST, True, policy).reasons == ("low_confidence",)
    assert recommend(verdict((REPORT, None)), post("x", reasons=["image_conflict"]), POST, True, policy).action is Action.REVIEW


def test_words_become_comparable():
    assert colors(["Marrón", "blanca y negras"]) == {"cafe", "blanco", "negro"} and colors(["Plomo"]) == colors(["gris"])
    assert colors(["naranja"]) == colors(["anaranjada"]) == {"naranja"} and colors(["canela"]) == {"beige"} and colors([""]) == frozenset()
    assert (size("Pequeña"), size("grandes"), size("Medium"), size("Sin especificar"), size(None)) == ("1", "3", "2", None, None)
    assert text_hash(TEXT) == text_hash(TEXT.upper() + " [TELEFONO_ELIMINADO]!!") and text_hash("Perro perdido") is None
    assert 0.5 < kilometers(REPORT, replace(REPORT, latitude=-0.19)) < 2 and kilometers(REPORT, replace(REPORT, latitude=None)) is None


def test_the_look_of_a_photo_survives_another_size_and_not_another_photo():
    one, same, other = hashes(picture("a")), hashes(picture("a~")), hashes(picture("b"))
    assert one.sha256 != same.sha256 and (one.phash ^ same.phash).bit_count() <= 6 and (one.dhash ^ same.dhash).bit_count() <= 6
    assert (one.phash ^ other.phash).bit_count() > 12
    from io import BytesIO

    from PIL import Image
    flat = BytesIO()
    Image.new("RGB", (100, 100), "white").save(flat, "PNG")
    assert hashes(flat.getvalue()).phash is None and hashes(b"no image").phash is None


def test_the_copies_of_the_contracts_are_the_same():
    for copy, original in (("enrichment-v1", "enrichment/v1"), ("reports-v2", "reports/v2")):
        assert contracts.schema(copy).schema == json.loads((ROOT / "contracts/events" / original / "schema.json").read_text(encoding="utf-8"))


def test_events_become_items():
    item = contracts.external_item(contracts.enriched(enriched_event(post("x", sex=None))))
    assert (item.type, item.sex, item.size, item.colors, item.place) == ("LOST", None, "2", {"cafe"}, "La Carolina") and len(item.sources) == 2
    change = contracts.native(report_event("r", version=3, sex="UNKNOWN"))
    assert change.version == 3 and change.item.sex is None and change.item.text_hash == text_hash(TEXT) and change.item.active
    closed = contracts.native(report_event("r", 4, "ReportClosed", "CLOSED"))
    assert not closed.item.active and closed.item.text == ""


@pytest.mark.parametrize("body", [b"no", b"[]", b"{}", enriched_event(post("x") | {"embedding": [1]}), enriched_event(post("x") | {"status": "IRRELEVANT"})])
def test_an_invalid_post_is_rejected_without_its_content(body):
    with pytest.raises(PermanentFailure, match="^invalid_message"):
        contracts.enriched(body)


def test_old_and_unknown_report_events_are_skipped_and_broken_ones_rejected():
    assert contracts.native(b'{"eventType": "ReportCreated", "payload": {"reportId": "x"}}') is None
    assert contracts.native(b'{"eventType": "Other", "payload": {"schemaVersion": 2}}') is None
    published = json.loads(report_event("external"))
    published["payload"]["origin"] = {"kind": "EXTERNAL", "postId": published["aggregateId"]}
    assert contracts.native(json.dumps(published).encode()) is None  # it comes from a post that is already here
    with pytest.raises(PermanentFailure):
        contracts.native(b'{"eventType": "ReportCreated", "payload": {"schemaVersion": 3}}')
