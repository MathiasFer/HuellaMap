#!/usr/bin/env python3
"""Private, SDK-backed storage intermediary for the scoped photo prefix."""
from datetime import datetime, timezone
from http import HTTPStatus as Status
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import ssl
from time import monotonic
from threading import BoundedSemaphore, Lock
from urllib.parse import urlsplit
from uuid import uuid4

from renewal_client import MAX_CSR_BYTES, renew_certificate
from storage_scope import OBJECT_PREFIX, approved_bucket

from boto3 import Session
from botocore.config import Config

LIMIT = 5 * 1024 * 1024
KEY = re.compile(re.escape(OBJECT_PREFIX) + r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
DURATION = re.compile(r"seconds=([0-9]{1,3})")
CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp"}
PEER = ("URI", "urn:huellamap:reports:storage-pilot")
ROOT = Path("/etc/hm36-storage")
SESSION_FILE = Path("/run/hm36-storage-credentials/session.json")


def file_stamp(path):
    stat = path.stat()
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


class Storage:
    def __init__(self, bucket):
        self.bucket = approved_bucket(bucket)
        self.client_lock = Lock()
        self.stamp = None
        self.current = None
        self.expiry = None

    def session(self):
        with self.client_lock:
            stamp = file_stamp(SESSION_FILE)
            now = datetime.now(timezone.utc)
            if stamp != self.stamp:
                data = json.loads(SESSION_FILE.read_text())
                expiry = datetime.fromisoformat(data["Expiration"])
                if expiry <= now:
                    raise ValueError("Scoped credentials expired")
                client = Session().client(
                    "s3", region_name=os.environ["AWS_REGION"],
                    aws_access_key_id=data["AccessKeyId"],
                    aws_secret_access_key=data["SecretAccessKey"],
                    aws_session_token=data["SessionToken"],
                    config=Config(signature_version="s3v4", connect_timeout=3, read_timeout=5,
                                  retries={"total_max_attempts": 1}, max_pool_connections=16,
                                  s3={"addressing_style": "virtual"}),
                    endpoint_url=f"https://s3.{os.environ['AWS_REGION']}.amazonaws.com",
                )
                self.current, self.expiry, self.stamp = client, expiry, stamp
            remaining = int((self.expiry - now).total_seconds())
            if remaining <= 5:
                raise ValueError("Scoped credentials expired or expiring")
            return self.current, remaining

    def put(self, data, content_type):
        key = OBJECT_PREFIX + str(uuid4())
        client, _ = self.session()
        client.put_object(Bucket=self.bucket, Key=key, Body=data,
                          ContentType=content_type, ServerSideEncryption="AES256")
        return key

    def get(self, key):
        client, _ = self.session()
        result = client.get_object(Bucket=self.bucket, Key=key)
        with result["Body"] as stream:
            if result["ContentLength"] > LIMIT:
                raise ValueError("Stored image exceeds configured size")
            body = stream.read(LIMIT + 1)
            if len(body) != result["ContentLength"]:
                raise ValueError("Invalid stored image length")
        return body, result.get("ContentType", "application/octet-stream")

    def delete(self, key):
        client, _ = self.session()
        client.delete_object(Bucket=self.bucket, Key=key)

    def sign(self, key, seconds):
        client, available = self.session()
        client.head_object(Bucket=self.bucket, Key=key)
        seconds = min(seconds, available - 5)
        if seconds < 1:
            raise ValueError("Scoped credentials expire too soon")
        now = datetime.now(timezone.utc)
        url = client.generate_presigned_url("get_object", Params={
            "Bucket": self.bucket, "Key": key,
            "ResponseCacheControl": "private, no-store",
        }, ExpiresIn=seconds)
        return {"url": url, "expiresAt": datetime.fromtimestamp(
            int(now.timestamp()) + seconds, timezone.utc).isoformat()}


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, storage):
        super().__init__(address, Request)
        self.storage = storage
        self.in_flight = BoundedSemaphore(16)
        self.tls_lock = Lock()
        self.tls_version = None
        self.tls_context = None

    def process_request(self, request, address):
        if not self.in_flight.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.in_flight.release()
            raise

    def context(self):
        with self.tls_lock:
            # A single atomic symlink swap selects a complete certificate generation.
            directory = (ROOT / "tls-current").resolve(strict=True)
            paths = tuple(directory / name for name in ("server.crt", "server.key", "clients-ca.crt"))
            version = (directory, *map(file_stamp, paths))
            if version != self.tls_version:
                tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                tls.minimum_version = ssl.TLSVersion.TLSv1_2
                tls.load_cert_chain(paths[0], paths[1])
                tls.load_verify_locations(paths[2])
                tls.verify_mode = ssl.CERT_REQUIRED
                self.tls_version, self.tls_context = version, tls
            return self.tls_context

    def process_request_thread(self, request, address):
        try:
            request.settimeout(5)
            with self.context().wrap_socket(request, server_side=True) as secure:
                self.finish_request(secure, address)
        except (ValueError, OSError):
            pass
        finally:
            request.close()
            self.in_flight.release()

    def handle_error(self, request, client_address):
        print("Storage connection failed.", flush=True)


class Request(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def respond(self, status, body=b"", content_type="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_storage(self):
        if PEER not in self.connection.getpeercert().get("subjectAltName", ()):
            return self.respond(Status.FORBIDDEN)
        path = urlsplit(self.path)
        if path.scheme or path.netloc or path.fragment:
            return self.respond(Status.FORBIDDEN)
        if path.path == "/renew-client-certificate":
            if os.environ.get("REPORTS_CSR_RENEWAL_ENABLED") != "true":
                return self.respond(Status.NOT_FOUND)
            if self.command != "POST" or path.query:
                return self.respond(Status.METHOD_NOT_ALLOWED)
            length = self.headers.get_all("Content-Length") or []
            if (len(length) != 1 or not re.fullmatch(r"[0-9]{1,4}", length[0])
                    or self.headers.get("Transfer-Encoding")
                    or self.headers.get_content_type() != "application/pkcs10"):
                return self.respond(Status.BAD_REQUEST)
            size = int(length[0])
            if not 0 < size <= MAX_CSR_BYTES:
                return self.respond(Status.REQUEST_ENTITY_TOO_LARGE)
            deadline = monotonic() + 5
            body = bytearray()
            while len(body) < size:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return self.respond(Status.REQUEST_TIMEOUT)
                self.connection.settimeout(remaining)
                chunk = self.rfile.read1(size - len(body))
                if not chunk:
                    return self.respond(Status.BAD_REQUEST)
                body.extend(chunk)
            return self.respond(Status.OK, renew_certificate(body), "application/pem-certificate-chain")
        store = self.server.storage
        if self.command == "POST" and path.path == "/objects" and not path.query:
            length = self.headers.get_all("Content-Length") or []
            content = self.headers.get_content_type()
            if len(length) != 1 or not re.fullmatch(r"[0-9]{1,7}", length[0]) or self.headers.get("Transfer-Encoding"):
                return self.respond(Status.BAD_REQUEST)
            if not 0 < int(length[0]) <= LIMIT:
                return self.respond(Status.REQUEST_ENTITY_TOO_LARGE)
            if content not in CONTENT_TYPES:
                return self.respond(Status.UNSUPPORTED_MEDIA_TYPE)
            remaining = int(length[0])
            deadline = monotonic() + 10
            body = bytearray()
            while remaining:
                seconds = deadline - monotonic()
                if seconds <= 0:
                    return self.respond(Status.REQUEST_TIMEOUT)
                self.connection.settimeout(min(5, seconds))
                chunk = self.rfile.read1(min(65536, remaining))
                if not chunk:
                    return self.respond(Status.BAD_REQUEST)
                body.extend(chunk)
                remaining -= len(chunk)
            self.connection.settimeout(5)
            return self.respond(Status.CREATED, json.dumps({"key": store.put(bytes(body), content)}).encode())

        route, _, key = path.path.lstrip("/").partition("/")
        if route not in {"objects", "sign"} or not KEY.fullmatch(key):
            return self.respond(Status.FORBIDDEN)
        if route == "objects" and not path.query:
            if self.command == "GET":
                body, content = store.get(key)
                return self.respond(Status.OK, body, content)
            if self.command == "DELETE":
                store.delete(key)
                return self.respond(Status.NO_CONTENT)
        if route == "sign" and self.command == "POST":
            match = DURATION.fullmatch(path.query)
            if match is None or not 1 <= int(match[1]) <= 900:
                return self.respond(Status.BAD_REQUEST)
            return self.respond(Status.OK, json.dumps(store.sign(key, int(match[1]))).encode())
        return self.respond(Status.METHOD_NOT_ALLOWED)

    def dispatch(self):
        try:
            return self.handle_storage()
        except (OSError, ValueError):
            return self.respond(Status.SERVICE_UNAVAILABLE)
        except Exception:
            # SDK exceptions can contain upstream diagnostics. Never log them.
            return self.respond(Status.BAD_GATEWAY)

    do_GET = do_POST = do_DELETE = dispatch


if __name__ == "__main__":
    if os.geteuid() == 0:
        raise SystemExit("Storage intermediary must run without root privileges")
    bind = os.environ["STORAGE_BIND_ADDRESS"]
    address = ipaddress.ip_address(bind)
    if not (address.is_private or address.is_loopback):
        raise SystemExit("Use a private broker listener")
    with Server((bind, 8443), Storage(os.environ["STORAGE_BUCKET"])) as listener:
        listener.serve_forever()
