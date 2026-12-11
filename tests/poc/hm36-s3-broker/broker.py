#!/usr/bin/env python3
"""Disposable mTLS-to-S3 proof of concept. Never run against another bucket."""

import base64
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen
import uuid

ACCOUNT = "485209667102"
REGION = "us-east-1"
IDENTITY = "urn:huellamap:reports:poc"
KEY = re.compile(r"reports/[0-9a-f]{32}")
LIMIT = 5 * 1024 * 1024
IMAGE = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j1ioAAAAASUVORK5CYII="
)


def aws(args, env=None):
    return subprocess.run(
        ["aws", "--region", REGION, "--no-cli-pager", *args],
        env=env, capture_output=True, timeout=20, check=False,
    )


def output(result):
    if result.returncode:
        raise RuntimeError("AWS operation failed")
    return result.stdout


def scoped_session(bucket, config):
    policy = {"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
        "Resource": f"arn:aws:s3:::{bucket}/reports/*",
    }]}
    session = json.loads(output(aws([
        "sts", "assume-role", "--role-arn", f"arn:aws:iam::{ACCOUNT}:role/LabRole",
        "--role-session-name", "hm36-storage-broker", "--duration-seconds", "900",
        "--policy", json.dumps(policy),
    ])))["Credentials"]
    return {
        "PATH": os.environ["PATH"], "AWS_CONFIG_FILE": str(config),
        "AWS_EC2_METADATA_DISABLED": "true", "AWS_RETRY_MODE": "standard",
        "AWS_MAX_ATTEMPTS": "2", "AWS_ACCESS_KEY_ID": session["AccessKeyId"],
        "AWS_SECRET_ACCESS_KEY": session["SecretAccessKey"],
        "AWS_SESSION_TOKEN": session["SessionToken"],
    }


class Storage:
    def __init__(self, bucket, env):
        self.bucket = bucket
        self.env = env
        self.created = set()

    def call(self, operation, key, *args):
        return aws(["s3api", operation, "--bucket", self.bucket, "--key", key, *args], self.env)

    def put(self, payload):
        key = "reports/" + uuid.uuid4().hex
        with tempfile.NamedTemporaryFile() as f:
            f.write(payload)
            f.flush()
            output(self.call("put-object", key, "--body", f.name,
                             "--content-type", "image/png", "--server-side-encryption", "AES256"))
        self.created.add(key)
        return key

    def get(self, key):
        with tempfile.NamedTemporaryFile() as f:
            output(self.call("get-object", key, f.name))
            return Path(f.name).read_bytes()

    def delete(self, key):
        output(self.call("delete-object", key))
        self.created.discard(key)

    def sign(self, key, seconds):
        output(self.call("head-object", key))
        return output(aws(["s3", "presign", f"s3://{self.bucket}/{key}",
                           "--expires-in", str(seconds)], self.env)).decode().strip()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def send(self, status, body=b"", content_type="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def route(self):
        peer = self.connection.getpeercert()
        if ("URI", IDENTITY) not in peer.get("subjectAltName", ()):
            return self.send(HTTPStatus.FORBIDDEN)
        route = urlsplit(self.path)
        store = self.server.storage
        try:
            if self.command == "POST" and route.path == "/objects" and not route.query:
                length = self.headers.get("Content-Length", "")
                if not length.isascii() or not length.isdecimal() or not 0 < int(length) <= LIMIT:
                    return self.send(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                if self.headers.get_content_type() != "image/png":
                    return self.send(HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
                payload = self.rfile.read(int(length))
                if len(payload) != int(length) or not payload.startswith(b"\x89PNG\r\n\x1a\n"):
                    return self.send(HTTPStatus.BAD_REQUEST)
                return self.send(HTTPStatus.CREATED, json.dumps({"key": store.put(payload)}).encode())

            prefix, _, key = route.path.lstrip("/").partition("/")
            if prefix not in ("objects", "presign") or not KEY.fullmatch(key):
                return self.send(HTTPStatus.FORBIDDEN)
            if prefix == "objects" and not route.query and self.command == "GET":
                return self.send(HTTPStatus.OK, store.get(key), "image/png")
            if prefix == "objects" and not route.query and self.command == "DELETE":
                store.delete(key)
                return self.send(HTTPStatus.NO_CONTENT)
            if prefix == "presign" and self.command == "POST":
                ttl = parse_qs(route.query).get("ttl", [])
                if len(ttl) != 1 or not re.fullmatch("[0-9]{1,3}", ttl[0]) or not 1 <= int(ttl[0]) <= 900:
                    return self.send(HTTPStatus.BAD_REQUEST)
                return self.send(HTTPStatus.OK, json.dumps({"url": store.sign(key, int(ttl[0]))}).encode())
            return self.send(HTTPStatus.METHOD_NOT_ALLOWED)
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            return self.send(HTTPStatus.BAD_GATEWAY)

    do_POST = do_GET = do_DELETE = route


def exchange(base, path, context, method="GET", data=None):
    request = Request(base + path, data=data, method=method, headers={"Content-Type": "image/png"})
    try:
        with urlopen(request, context=context, timeout=12) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, b""


def run(bucket, directory, java_jar=None):
    config = directory / "aws-config"
    config.write_text("[default]\ns3 =\n    signature_version = s3v4\n")
    env = scoped_session(bucket, config)
    storage = Storage(bucket, env)
    with tempfile.NamedTemporaryFile() as f:
        f.write(IMAGE)
        f.flush()
        outside = storage.call("put-object", "outside/canary", "--body", f.name)
        if outside.returncode == 0:
            storage.call("delete-object", "outside/canary")
            raise AssertionError("Scoped session could write outside the prefix")
        assert b"AccessDenied" in outside.stderr
    unrelated = aws(["ssm", "get-parameter", "--name", "/huellamap/qa/hm36-storage-poc-nonexistent"], env)
    assert unrelated.returncode != 0 and b"AccessDenied" in unrelated.stderr
    print("IAM: scoped session denies S3 outside prefix and unrelated SSM", flush=True)

    server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_tls.minimum_version = ssl.TLSVersion.TLSv1_2
    server_tls.load_cert_chain(directory / "server.crt", directory / "server.key")
    server_tls.load_verify_locations(directory / "ca.crt")
    server_tls.verify_mode = ssl.CERT_REQUIRED
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.storage = storage
    server.socket = server_tls.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"https://localhost:{server.server_port}"
        no_cert = ssl.create_default_context(cafile=str(directory / "ca.crt"))
        try:
            exchange(base, "/objects", no_cert, "POST", IMAGE)
        except (ssl.SSLError, URLError, ConnectionError):
            pass
        else:
            raise AssertionError("Anonymous TLS request succeeded")
        wrong = ssl.create_default_context(cafile=str(directory / "ca.crt"))
        wrong.load_cert_chain(directory / "wrong.crt", directory / "wrong.key")
        assert exchange(base, "/objects", wrong, "POST", IMAGE)[0] == 403
        trusted = ssl.create_default_context(cafile=str(directory / "ca.crt"))
        trusted.load_cert_chain(directory / "client.crt", directory / "client.key")
        assert exchange(base, "/objects/outside/canary", trusted)[0] == 403
        assert exchange(base, "/presign/reports/../outside/canary?ttl=60", trusted, "POST")[0] == 403
        print("mTLS: missing certificate and wrong workload rejected; outside keys denied", flush=True)

        started = time.monotonic()
        code, body = exchange(base, "/objects", trusted, "POST", IMAGE)
        assert code == 201
        key = json.loads(body)["key"]
        put_ms = (time.monotonic() - started) * 1000
        started = time.monotonic()
        assert exchange(base, "/objects/" + key, trusted) == (200, IMAGE)
        get_ms = (time.monotonic() - started) * 1000
        assert exchange(base, f"/presign/{key}?ttl=901", trusted, "POST")[0] == 400
        code, body = exchange(base, f"/presign/{key}?ttl=5", trusted, "POST")
        assert code == 200
        url = json.loads(body)["url"]
        signing = parse_qs(urlsplit(url).query)
        assert urlsplit(url).scheme == "https" and signing["X-Amz-Expires"] == ["5"]
        assert "X-Amz-Security-Token" in signing
        assert exchange(url, "", None) == (200, IMAGE)
        assert exchange(url + "&" + urlencode({"tampered": "1"}), "", None)[0] == 403
        time.sleep(6)
        assert exchange(url, "", None)[0] == 403
        assert exchange(base, "/objects/" + key, trusted, "DELETE")[0] == 204
        missing = storage.call("head-object", key)
        assert missing.returncode != 0  # No ListBucket means S3 may return 403 for missing keys.
        print(f"S3: upload, download, presign, tamper/expiry rejection and delete passed; "
              f"single-sample put={put_ms:.0f}ms get={get_ms:.0f}ms", flush=True)
        if java_jar:
            result = subprocess.run(
                ["java", "-jar", java_jar, base,
                 str(directory / "client.p12"), str(directory / "trust.p12")],
                env={"PATH": os.environ["PATH"]}, capture_output=True,
                text=True, timeout=35, check=False,
            )
            if result.returncode or not result.stdout.startswith("JAVA ObjectStorage:"):
                raise RuntimeError("Java storage port probe failed")
            print(result.stdout.strip(), flush=True)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        for key in tuple(storage.created):
            storage.delete(key)


if __name__ == "__main__":
    bucket, folder, *optional_jar = sys.argv[1:]
    if not re.fullmatch(r"hm36-qa-storage-poc-485209667102-[0-9a-f]{8}", bucket):
        raise SystemExit("Unexpected proof-of-concept bucket")
    try:
        run(bucket, Path(folder), *optional_jar)
    except (Exception, KeyboardInterrupt) as error:
        raise SystemExit(f"PoC failed ({type(error).__name__}); credentials and URLs suppressed.") from None
