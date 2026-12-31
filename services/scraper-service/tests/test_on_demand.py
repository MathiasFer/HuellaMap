"""Which interval is read, and who may ask for it."""
import threading
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import jwt
import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from huellamap_scraper import worker
from huellamap_scraper.adapters import api
from huellamap_scraper.config import Settings
from huellamap_scraper.domain.coverage import EARLIEST, WINDOW, Coverage, extend, missed, pending_from

NOW, HOUR = EARLIEST + timedelta(days=10), timedelta(hours=1)
ISSUER, KEY, OTHER = "https://id.example.org/realms/huellamap", *(rsa.generate_private_key(65537, 2048) for _ in range(2))


def test_the_first_reading_takes_the_window_and_never_goes_before_the_first_day():
    assert EARLIEST == datetime(2026, 12, 28, 5, tzinfo=UTC)
    assert pending_from(None, NOW, HOUR) == NOW - timedelta(hours=36)
    assert pending_from(None, EARLIEST + HOUR, HOUR) == EARLIEST
    assert pending_from(Coverage(EARLIEST, EARLIEST), EARLIEST + HOUR, HOUR) == EARLIEST  # the overlap does not go before either


def test_only_what_is_not_covered_is_read_again():
    assert pending_from(Coverage(NOW - 30 * HOUR, NOW - 5 * HOUR), NOW, 2 * HOUR) == NOW - 7 * HOUR
    assert pending_from(Coverage(NOW - 90 * HOUR, NOW - 36 * HOUR), NOW, 2 * HOUR) == NOW - WINDOW
    assert missed(Coverage(NOW - 30 * HOUR, NOW - 5 * HOUR), NOW) is None


def test_a_gap_older_than_the_window_is_shown_and_not_joined():
    old = Coverage(NOW - 90 * HOUR, NOW - 50 * HOUR)
    assert missed(old, NOW) == (NOW - 50 * HOUR, NOW - WINDOW)
    assert extend(old, NOW - WINDOW, NOW) == Coverage(NOW - WINDOW, NOW)
    assert extend(Coverage(NOW - 30 * HOUR, NOW - 5 * HOUR), NOW - 7 * HOUR, NOW) == Coverage(NOW - 30 * HOUR, NOW)


def test_an_error_while_closing_does_not_hide_the_stop(monkeypatch):
    stopping, taken = threading.Event(), []

    def run_once(*_):
        taken.append(1)
        stopping.set()  # the signal arrives, and the closing of the connection fails
        raise psycopg.OperationalError("another command is already in progress")
    monkeypatch.setattr(worker, "connect", lambda _url: nullcontext())
    monkeypatch.setattr(worker, "single_run", lambda _connection: nullcontext())
    monkeypatch.setattr(worker, "PostgresRuns", lambda _connection: SimpleNamespace(interrupt_abandoned=lambda: None))
    monkeypatch.setattr(worker, "announce_last", lambda *_: None)
    monkeypatch.setattr(worker, "run_once", run_once)
    worker.serve(SimpleNamespace(database_url=""), stopping, poll_seconds=60)
    assert taken == [1]


def test_the_overlap_is_15_minutes_unless_it_is_configured(monkeypatch):
    monkeypatch.delenv("HUELLAMAP_OVERLAP_MINUTES", raising=False)
    assert Settings.from_env().overlap == timedelta(minutes=15)
    monkeypatch.setenv("HUELLAMAP_OVERLAP_MINUTES", "60")
    assert Settings.from_env().overlap == HOUR


@pytest.mark.parametrize("minutes", ["-1", "721"])
def test_the_overlap_is_small(monkeypatch, minutes):
    monkeypatch.setenv("HUELLAMAP_OVERLAP_MINUTES", minutes)
    with pytest.raises(ValueError):
        Settings.from_env()


class Keys:
    def get_signing_key_from_jwt(self, token):
        return type("Key", (), {"key": KEY.public_key()})


@pytest.fixture
def client(monkeypatch, tmp_path):
    (tmp_path / "sources.json").write_text("[]")
    for name, value in {"OIDC_ISSUER_URI": ISSUER, "OIDC_AUDIENCE": "reports-service", "HUELLAMAP_SOURCES_FILE": str(tmp_path / "sources.json")}.items():
        monkeypatch.setenv(name, value)
    api.app.dependency_overrides[api.get_keys] = Keys
    yield TestClient(api.app)
    api.app.dependency_overrides.clear()


def token(key=KEY, **changes):
    claims = {"iss": ISSUER, "aud": "reports-service", "sub": str(uuid4()), "exp": datetime.now(UTC) + timedelta(minutes=5),
              "realm_access": {"roles": ["ADMIN"]}} | changes
    return jwt.encode({name: value for name, value in claims.items() if value is not None}, key, "RS256")


@pytest.mark.parametrize(("method", "path"), [("GET", "/api/scraper/status"), ("POST", "/api/scraper/collections")])
def test_only_an_administrator_may_enter(client, method, path):
    def answer(value):
        return client.request(method, path, headers={"Authorization": f"Bearer {value}"} if value else {}).status_code
    assert answer(None) == 401
    for bad in (token(OTHER), token(aud="account"), token(iss="https://other"), token(sub="name"), token(exp=datetime.now(UTC) - HOUR)):
        assert answer(bad) == 401
    for role in ("USER", "ORGANIZATION", "MODERATOR"):
        assert answer(token(realm_access={"roles": [role]})) == 403
    assert answer(token(realm_access=None)) == 403


def test_without_authorized_sources_nothing_starts(client):
    answer = client.post("/api/scraper/collections", headers={"Authorization": f"Bearer {token()}"})
    assert answer.status_code == 409 and "fuentes" in answer.json()["detail"]


def test_the_api_has_no_route_with_posts():
    assert set(api.app.openapi()["paths"]) == {"/health/live", "/health/ready", "/api/scraper/status", "/api/scraper/collections"}
