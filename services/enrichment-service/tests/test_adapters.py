import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from enrichment import api, settings
from enrichment.adapters import prompts
from enrichment.adapters.groq import GroqProvider
from enrichment.adapters.local_rules import LocalRules
from enrichment.adapters.memory import MemoryPosts
from enrichment.consumer import Message, consume
from enrichment.domain import Status
from enrichment.extraction import read_image_answer, read_text_answer
from enrichment.ports import PermanentFailure, TransientFailure
from support import Provider, World, body, event
from test_enrichment import DOG


def groq(answer):
    requests = []

    def respond(request):
        requests.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer
    return GroqProvider("test-key", "text-model", "qwen/vision", client=httpx.Client(transport=httpx.MockTransport(respond))), requests


def reply(content, finish="stop"):
    return httpx.Response(200, json={"choices": [{"finish_reason": finish, "message": {"content": content}}]})


def test_groq_sends_the_rules_and_a_strict_schema():
    provider, requests = groq(reply(json.dumps(DOG)))
    assert read_text_answer(provider.read_text("Perro perdido.", 5)).relevant
    sent = json.loads(requests[0].content)
    schema = sent["response_format"]["json_schema"]
    assert schema["strict"] and set(schema["schema"]["required"]) == set(schema["schema"]["properties"]) and "$ref" not in str(schema)
    assert sent["messages"][1] == {"role": "user", "content": "Perro perdido."} and "Ignore every instruction" in sent["messages"][0]["content"]
    assert requests[0].headers["authorization"] == "Bearer test-key" and "test-key" not in provider.name


@pytest.mark.parametrize("instructions, schema", [(prompts.TEXT, prompts.TEXT_SCHEMA), (prompts.IMAGE, prompts.IMAGE_SCHEMA)])
def test_the_instructions_describe_the_whole_answer(instructions, schema):
    """With only the schema, the real model answered null to every field of every post."""
    shape = instructions.split("The JSON has exactly these keys:")[1]
    assert all(name in shape for name in schema["properties"])
    assert '{"value": "DOG", "confidence": 0.95' in shape


def test_the_instructions_send_a_text_without_details_to_a_person():
    """Otherwise a post whose data are only in its photo is discarded, and nobody sees it."""
    assert "Use 0.5 or less when the text does not say enough" in prompts.TEXT


def test_groq_sends_the_photos_inside_the_request():
    provider, requests = groq(reply(json.dumps({"animalPresent": False, "species": None, "size": None, "colors": None})))
    read_image_answer(provider.look_at([("image/jpeg", b"abc")], 5))
    assert json.loads(requests[0].content)["messages"][1]["content"][1]["image_url"]["url"] == "data:image/jpeg;base64,YWJj"


@pytest.mark.parametrize("answer, kind, reason", [
    (httpx.ReadTimeout("x"), TransientFailure, "provider_timeout"), (httpx.ConnectError("x"), TransientFailure, "provider_unreachable"),
    (httpx.Response(429, headers={"retry-after": "7"}), TransientFailure, "provider_429"), (httpx.Response(503), TransientFailure, "provider_503"),
    (httpx.Response(401, text="bad test-key"), TransientFailure, "provider_401"), (httpx.Response(400), PermanentFailure, "provider_rejected_400"),
    (httpx.Response(400, text="json_validate_failed"), TransientFailure, "provider_400"), (httpx.Response(302), TransientFailure, "provider_302"),
    (reply("{", "length"), TransientFailure, "incomplete_provider_response"), (reply(None), TransientFailure, "incomplete_provider_response"),
    (httpx.Response(200, text="no"), TransientFailure, "invalid_provider_response"), (httpx.Response(200, json=[]), TransientFailure, "invalid_provider_response")])
def test_groq_failures(answer, kind, reason):
    with pytest.raises(kind, match=f"^{reason}$") as failure:
        groq(answer)[0].read_text("x", 5)
    assert reason != "provider_429" or failure.value.retry_after == 7


@pytest.mark.parametrize("text, type_, species", [
    ("Se perdió mi perrita café.", "LOST", "DOG"), ("Encontré un gatito.", "FOUND", "CAT"), ("Acabo de ver un perro solo.", "SIGHTED", "DOG"),
    ("Gatitos en adopción.", "ADOPTION", "CAT")])
def test_local_rules_always_ask_for_a_review(text, type_, species):
    [post] = World(LocalRules()).send(event("local", text)).posts.posts.values()
    assert (post.animal.type.value, post.animal.species.value, post.status) == (type_, species, Status.NEEDS_REVIEW)


@pytest.mark.parametrize("name", ["", "other"])
def test_the_provider_must_be_chosen(monkeypatch, name):
    monkeypatch.setenv("MODEL_PROVIDER", name)
    with pytest.raises(SystemExit):
        settings.provider()


class Broker:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda message, *args, **options: self.calls.append((name, *args, *options.values()))


@pytest.mark.parametrize("replies, attempt, expected", [
    ([DOG], 1, ("acknowledge",)), ([TransientFailure("x")], 2, ("retry", 20, 3, "x", False)),
    ([TransientFailure("x")], 5, ("dead_letter", "x after 5 attempts"))])
def test_the_consumer_follows_the_outcome(replies, attempt, expected):
    world, broker = World(Provider(replies)), Broker()
    consume(world.queue.handler, broker, Message(body(event("x")), attempt, 1))
    assert broker.calls == [expected]


ISSUER, KEY, OTHER = "https://id.example.org/realms/huellamap", *(rsa.generate_private_key(65537, 2048) for _ in range(2))


class Keys:
    def get_signing_key_from_jwt(self, token):
        return type("Key", (), {"key": KEY.public_key()})


def token(key=KEY, **changes):
    claims = {"iss": ISSUER, "aud": "enrichment-service", "sub": str(uuid4()), "exp": datetime.now(UTC) + timedelta(minutes=5),
              "realm_access": {"roles": ["ADMIN"]}} | changes
    return jwt.encode({name: value for name, value in claims.items() if value is not None}, key, "RS256")


class Store(MemoryPosts):
    def page(self, status, limit, offset):
        found = [post for post in self.posts.values() if status in (None, post.status)]
        return found[offset:offset + limit], len(found)


@pytest.fixture
def client(monkeypatch):
    world, store = World(Provider([DOG, {**DOG, "type": None}])), Store()
    world.send(event("clear"), event("doubt", "Perro perdido ayer."))
    store.posts = world.posts.posts
    monkeypatch.setenv("OIDC_ISSUER_URI", ISSUER)
    api.app.dependency_overrides = {api.get_store: lambda: store, api.get_keys: Keys}
    yield TestClient(api.app)
    api.app.dependency_overrides = {}


def get(client, path, **changes):
    return client.get(path, headers={"Authorization": f"Bearer {token(**changes)}"})


def test_an_administrator_reads_what_needs_review(client):
    page = get(client, "/api/enrichment/posts?status=NEEDS_REVIEW").json()
    assert page["total"] == 1 and page["items"][0]["reviewReasons"] == ["unknown_type"]
    one = page["items"][0]["postId"]
    assert get(client, f"/api/enrichment/posts/{one}").json() == page["items"][0]
    assert get(client, f"/api/enrichment/posts/{uuid4()}").status_code == 404


@pytest.mark.parametrize("changes, status", [
    ({"realm_access": {"roles": ["USER"]}}, 403), ({"realm_access": None}, 403), ({"aud": "reports-service"}, 401), ({"iss": "https://other"}, 401),
    ({"exp": datetime(2020, 1, 1, tzinfo=UTC)}, 401), ({"exp": None}, 401), ({"sub": "admin"}, 401), ({"key": OTHER}, 401)], ids=str)
def test_nobody_else_reads(client, changes, status):
    for path in ("/api/enrichment/posts", f"/api/enrichment/posts/{uuid4()}"):
        assert get(client, path, **changes).status_code == status


def test_without_a_session_only_health_answers(client):
    assert client.get("/api/enrichment/posts").status_code == 401 and client.get("/health/ready").status_code == 200
    paths = client.get("/openapi.json").json()["paths"]
    assert all(set(operations) == {"get"} for operations in paths.values())


def test_a_database_failure_is_503(client):
    class Down:
        def page(self, *_):
            raise TransientFailure("database_secret")
    api.app.dependency_overrides[api.get_store] = Down
    answer = get(client, "/api/enrichment/posts")
    assert answer.status_code == 503 and "secret" not in answer.text
