import copy

import pytest

from huellamap_scraper.domain.identity import protect, redact_people
from huellamap_scraper.domain.privacy import sanitize
from huellamap_scraper.domain.sources import UnauthorizedSource, authorize
from datetime import date
from tests.feed import NOW, feed, fifty, from_profile, private_data, story


def hidden(text):
    return redact_people(sanitize(text)[0])


@pytest.mark.parametrize("text, secret, kind", [
    ("Contactar a María Pérez", "María", "PERSON_NAME"), ("contactarse con Juan de la Cruz por favor", "Cruz", "PERSON_NAME"),
    ("Soy Ana Belén Torres", "Torres", "PERSON_NAME"), ("Mi nombre es Luis Mora.", "Mora", "PERSON_NAME"),
    ("Dueña: Carla Ruiz", "Ruiz", "PERSON_NAME"), ("Sra. Rosa Vaca", "Vaca", "PERSON_NAME"), ("Dr. Pablo León", "León", "PERSON_NAME"),
    ("LLAMAR A JUAN PEREZ", "PEREZ", "PERSON_NAME"), ("Cuenta a nombre de Eva Solís", "Solís", "PERSON_NAME"),
    ("Preguntar por Don Manuel Toapanta", "Toapanta", "PERSON_NAME"), ("Att. Diego Paz", "Paz", "PERSON_NAME"),
    ("Llamar al señor Iván Rea", "Rea", "PERSON_NAME"), ("Escríbeme @carla.ruiz", "carla", "HANDLE"),
    ("https://www.instagram.com/carla", "carla", "LINK"), ("fb.com/carla.ruiz", "carla", "LINK"),
    ("+57 300 123 4567", "300", "PHONE"), ("Telf 2345678", "2345678", "PHONE"), ("Llama 0987654321", "0987", None)])
def test_hides_people(text, secret, kind):
    clean, found = hidden(text)
    assert secret not in clean and "ELIMINAD" in clean
    assert kind is None or kind in found
    assert redact_people(clean) == (clean, set())


@pytest.mark.parametrize("text", [
    "Mi perrita se llama Luna", "Responde al nombre de Toby", "Se perdió en La Floresta, Quito", "Avenida 10 de Agosto y Colón",
    "Tiene 3 años y collar rojo", "Contactar con Urgencia", "Está con Vacunas al día"])
def test_keeps_the_facts_of_the_animal(text):
    assert hidden(text) == (text, set())


def test_a_profile_leaves_no_trace_and_keeps_one_identity():
    [first] = feed([story(1, from_profile(1))]).posts
    [again] = feed([story(2, from_profile(1))]).posts
    protect(first), protect(again)
    assert first.identity == again.identity and first.source_id == "PROFILE"
    assert first.post_url == "https://www.facebook.com/groups/100/posts/1001/"
    assert not private_data(repr(first))
    before = copy.deepcopy(first)
    assert protect(first) == before


def test_no_private_data_in_fifty_posts():
    posts = [protect(post) for post in feed(fifty()).posts]
    assert len(posts) == 50 and not private_data(repr([(p.description, p.post_url, p.source_id, p.shared_in) for p in posts]))


GOOD = {"url": "https://www.facebook.com/groups/1/", "visibility": "PUBLIC", "basis": "Autorizado por escrito",
        "approved_on": "2026-12-01", "expires_on": "2027-01-01"}


def test_an_authorized_source():
    assert authorize(GOOD, "1", date(2026, 12, 29)).key == "1"


@pytest.mark.parametrize("change", [{"visibility": "PRIVATE"}, {"basis": " "}, {"expires_on": "2026-12-29"}, {"approved_on": "2026-12-30"},
                                    {"expires_on": None}, {"extra": 1}], ids=str)
def test_a_source_without_a_valid_authorization_is_refused(change):
    with pytest.raises(UnauthorizedSource):
        authorize(GOOD | change, "1", date(2026, 12, 29))


@pytest.mark.parametrize("entry, key", [("https://www.facebook.com/groups/1/", "1"), (GOOD, None)])
def test_a_plain_link_or_another_page_is_refused(entry, key):
    with pytest.raises(UnauthorizedSource):
        authorize(entry, key, date(2026, 12, 29))
