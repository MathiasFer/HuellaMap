import time
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import httpx
import jwt
import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from dedup import settings
from dedup.adapters.images import MAX_BYTES, ReportImages, ReportsGeocoder, S3Images
from dedup.api import app, get_index, get_keys
from dedup.ports import TransientFailure

KEY, STRANGER = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))
ISSUER, URL = "http://issuer.example/realms/huellamap", "/api/deduplication/assessments"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("OIDC_ISSUER_URI", ISSUER)
    app.dependency_overrides[get_keys] = lambda: SimpleNamespace(get_signing_key_from_jwt=lambda token: SimpleNamespace(key=KEY.public_key()))
    app.dependency_overrides[get_index] = lambda: SimpleNamespace(page=lambda *_: ([], 0), last_event=lambda _: None)
    yield TestClient(app)
    app.dependency_overrides.clear()


def token(key=KEY, **changes):
    claims = {"iss": ISSUER, "aud": "deduplication-service", "sub": str(uuid4()), "exp": time.time() + 60,
              "realm_access": {"roles": ["ADMIN"]}} | changes
    return {"Authorization": "Bearer " + jwt.encode({name: value for name, value in claims.items() if value is not None}, key, "RS256")}


def test_only_an_administrator_reads_the_assessments(client):
    assert client.get(URL, headers=token()).json() == {"items": [], "total": 0}
    assert client.get(URL).status_code == 401 and client.get(f"{URL}/{uuid4()}").status_code == 401
    for changes in ({"key": STRANGER}, {"aud": "reports-service"}, {"iss": "http://other"}, {"exp": time.time() - 5}, {"exp": None}, {"sub": "me"}):
        assert client.get(URL, headers=token(**changes)).status_code == 401, changes
    for access in ({"roles": ["USER"]}, None, "ADMIN"):
        assert client.get(URL, headers=token(realm_access=access)).status_code == 403
    assert client.get(URL, headers=token(), params={"limit": 101}).status_code == 422
    assert client.get("/health/live").status_code == 200


def test_post_photos(monkeypatch):
    def reader(answer):
        def get_object(**_):
            if isinstance(answer, Exception):
                raise answer
            return {"Body": BytesIO(answer), "ContentLength": len(answer)}
        return S3Images(SimpleNamespace(get_object=get_object), "bucket")
    assert reader(b"photo").read("k") == b"photo" and reader(b"x" * (MAX_BYTES + 1)).read("k") is None
    assert reader(ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")).read("k") is None
    for failure in (ClientError({"Error": {"Code": "AccessDenied"}}, "GetObject"), EndpointConnectionError(endpoint_url="http://x")):
        with pytest.raises(TransientFailure, match="^storage_unavailable$"):
            reader(failure).read("k")


def http(*answers):
    asked, left = [], list(answers)

    def answer(request):
        asked.append(str(request.url))
        result = left.pop(0)
        if isinstance(result, Exception):
            raise result
        return result
    return httpx.Client(transport=httpx.MockTransport(answer)), asked


def test_report_photos_only_come_from_the_allowed_host():
    def read(*answers):
        client, asked = http(*answers)
        return ReportImages("http://reports:8080/", ("images.example",), client).read("r", "i"), asked
    link = httpx.Response(200, json={"url": "https://images.example/x?signature=1"})
    assert read(link, httpx.Response(200, content=b"photo")) == (
        b"photo", ["http://reports:8080/api/reports/r/images/i/public-url", "https://images.example/x?signature=1"])
    assert read(httpx.Response(404))[0] is None and read(link, httpx.Response(200, content=b"x" * (MAX_BYTES + 1)))[0] is None
    for bad in ("http://169.254.169.254/latest", "file:///etc/passwd", "https://images.example.evil.test/x"):
        with pytest.raises(TransientFailure, match="image_host_not_allowed"):
            read(httpx.Response(200, json={"url": bad}))
    for answers in ((httpx.Response(503),), (httpx.ConnectError("secret"),), (httpx.Response(200, text="no"),), (link, httpx.Response(302))):
        with pytest.raises(TransientFailure) as failure:
            read(*answers)
        assert "secret" not in str(failure.value)


def test_an_ambiguous_place_is_not_guessed():
    def locate(*points):
        client, asked = http(httpx.Response(200, json=[{"latitude": a, "longitude": b} for a, b in points]))
        found = ReportsGeocoder("http://reports", "Ecuador", client).locate("La Carolina")
        assert "Ecuador" in asked[0]
        return found
    assert locate((-0.18, -78.48), (-0.19, -78.48)) == (-0.18, -78.48)
    assert locate((-0.18, -78.48), (-2.9, -79.0)) is None and locate() is None
    with pytest.raises(TransientFailure):
        ReportsGeocoder("http://reports", "Ecuador", http(httpx.Response(429))[0]).locate("x")


def test_automatic_publication_needs_the_exact_word(monkeypatch):
    monkeypatch.delenv("AUTO_PUBLICATION_ENABLED", raising=False)
    assert settings.policy().enabled is False
    monkeypatch.setenv("AUTO_PUBLICATION_ENABLED", "true")
    assert settings.policy().enabled is True
    for value in ("True", "1", "yes"):
        monkeypatch.setenv("AUTO_PUBLICATION_ENABLED", value)
        with pytest.raises(SystemExit):
            settings.policy()
