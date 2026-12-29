import hashlib
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import quote_plus

import pytest
from PIL import Image

from huellamap_scraper.adapters import aws_lambda
from huellamap_scraper.adapters.http_images import CleanImageDownloader, HttpImageDownloader
from huellamap_scraper.application.ports import ImageRejected
from huellamap_scraper.image_safety import MAX_SIDE, UnsafeImage, clean
from tests.feed import Downloader, picture


def with_gps():
    exif = Image.Exif()
    exif[0x0112], exif[0x010F] = 6, "Camera of Juana"
    exif.get_ifd(0x8825)[1] = "S"
    return picture(exif=exif, comment=b"private comment")


def test_metadata_is_removed_and_the_rotation_is_applied():
    dirty = with_gps()
    assert b"Juana" in dirty and b"private comment" in dirty
    result = clean(dirty)
    assert (result.width, result.height) == (48, 64)
    assert not any(secret in result.content for secret in (b"Exif", b"Juana", b"private comment"))
    assert result.sha256 == hashlib.sha256(result.content).hexdigest() and clean(dirty) == result


@pytest.mark.parametrize("kind", ["PNG", "WEBP", "GIF"])
def test_other_formats_become_jpeg(kind):
    assert Image.open(io.BytesIO(clean(picture(kind=kind)).content)).format == "JPEG"


def test_data_after_the_image_is_lost_and_big_images_shrink():
    result = clean(picture(size=(4000, 1000)) + b"<script>hidden</script>")
    assert b"hidden" not in result.content and (result.width, result.height) == (MAX_SIDE, 400)


@pytest.mark.parametrize("content", [b"", b"<svg onload=alert(1)>", b"%PDF-1.7", picture()[:200], picture(kind="BMP"), picture(kind="TIFF"),
                                     picture(kind="PNG", size=(9000, 9000))], ids=range(7))
def test_unsafe_content_is_rejected(content):
    with pytest.raises(UnsafeImage):
        clean(content)


@pytest.mark.parametrize("url", ["http://scontent.fbcdn.net/1.jpg", "https://169.254.169.254/latest", "https://localhost/1.jpg",
                                 "https://evilfbcdn.net/1.jpg", "https://scontent.fbcdn.net@example.org/1.jpg",
                                 "https://scontent.fbcdn.net:8443/1.jpg", "file:///etc/passwd"])
def test_only_the_image_servers_can_be_reached(url):
    with pytest.raises(ImageRejected, match="host_not_allowed"):
        HttpImageDownloader().download(url)


def test_a_redirect_is_not_followed():
    visited = []

    class Server(BaseHTTPRequestHandler):
        def do_GET(self):
            visited.append(self.path)
            self.send_response(302)
            self.send_header("Location", "/internal")
            self.end_headers()

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(OSError):
            HttpImageDownloader()._opener.open(f"http://127.0.0.1:{server.server_port}/photo", timeout=5)
    finally:
        server.shutdown()
        server.server_close()
    assert visited == ["/photo"]


def test_the_scraper_never_receives_the_original_bytes():
    inner = Downloader()
    inner.download = lambda url: with_gps()
    assert b"Juana" not in CleanImageDownloader(inner).download("https://x")
    inner.download = lambda url: b"no image"
    with pytest.raises(ImageRejected):
        CleanImageDownloader(inner).download("https://x")


class FakeS3:
    class exceptions:
        class ClientError(Exception):
            def __init__(self, code):
                self.response = {"Error": {"Code": code}}

    def __init__(self, **objects):
        self.objects, self.writes, self.broken = objects, [], None

    def get_object(self, Bucket, Key):
        if Key == self.broken:
            raise self.exceptions.ClientError("SlowDown")
        if Key not in self.objects:
            raise self.exceptions.ClientError("NoSuchKey")
        content = self.objects[Key]
        return {"Body": io.BytesIO(content), "ContentLength": len(content), "ETag": f'"{hashlib.md5(content).hexdigest()}"'}

    def put_object(self, Bucket, Key, Body, ContentType):
        self.writes.append(Key)
        self.objects[Key] = Body


def upload(*keys):
    return {"Records": [{"s3": {"bucket": {"name": "b"}, "object": {"key": quote_plus(key)}}} for key in keys]}


def results(s3):
    return [json.loads(body) for key, body in s3.objects.items() if key.startswith("image-results/")]


def test_lambda_cleans_an_upload_once():
    s3 = FakeS3(**{"incoming/mi foto ñ.jpg": with_gps()})
    assert aws_lambda.handler(upload("incoming/mi foto ñ.jpg"), None, s3) == {"READY": 1}
    [result] = results(s3)
    assert result["objectKey"] == f"raw-posts/{result['sha256']}.jpg" and b"Juana" not in s3.objects[result["objectKey"]]
    assert s3.writes[-1].startswith("image-results/")  # the proof is written last
    writes = list(s3.writes)
    assert aws_lambda.handler(upload("incoming/mi foto ñ.jpg"), None, s3) == {"DUPLICATE": 1} and s3.writes == writes


def test_lambda_processes_again_when_the_upload_changes():
    s3 = FakeS3(**{"incoming/1": picture("red")})
    aws_lambda.handler(upload("incoming/1"), None, s3)
    s3.objects["incoming/1"] = picture("blue")
    assert aws_lambda.handler(upload("incoming/1"), None, s3) == {"READY": 1}


def test_lambda_rejects_ignores_and_misses_without_failing():
    s3 = FakeS3(**{"incoming/bad": b"no image", "raw-posts/x.jpg": picture()})
    assert aws_lambda.handler(upload("incoming/bad", "raw-posts/x.jpg", "incoming/gone"), None, s3) == {
        "REJECTED": 1, "IGNORED": 1, "MISSING": 1}
    [result] = results(s3)
    assert (result["status"], result["reason"]) == ("REJECTED", "not_a_valid_image")


def test_lambda_fails_after_the_other_records_when_s3_fails():
    s3 = FakeS3(**{"incoming/1": picture(), "incoming/2": picture("red")})
    s3.broken = "incoming/1"
    with pytest.raises(RuntimeError):
        aws_lambda.handler(upload("incoming/1", "incoming/2"), None, s3)
    assert len(results(s3)) == 1
