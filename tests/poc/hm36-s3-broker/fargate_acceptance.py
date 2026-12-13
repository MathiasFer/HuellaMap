#!/usr/bin/env python3
"""Acceptance probe for the synthetic Reports task only. No credentials are printed."""
import base64
import binascii
import concurrent.futures
from datetime import datetime, timedelta, timezone
import json
import os
import random
import re
import secrets
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from uuid import NAMESPACE_URL, uuid5
import zlib

ISSUER = os.environ.get("HM36_PILOT_ISSUER", "")


def b64(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=")


def token(subject, issuer=ISSUER):
    if not issuer:
        raise ValueError("Set the isolated synthetic issuer.")
    now = int(time.time())
    head = b64(json.dumps({"alg": "RS256", "kid": "hm36-synthetic", "typ": "JWT"}).encode())
    claims = b64(json.dumps({"iss": issuer, "aud": "reports-service",
                             "sub": str(uuid5(NAMESPACE_URL, "hm36-isolated/" + subject)),
                             "iat": now, "exp": now + 300, "scope": "reports:read",
                             "realm_access": {"roles": ["USER"]}}).encode())
    body = head + b"." + claims
    signature = subprocess.run(
        ["openssl", "dgst", "-sha256", "-sign", "issuer.key"], input=body,
        capture_output=True, check=True, timeout=10,
    ).stdout
    return (body + b"." + b64(signature)).decode()


def request(url, method="GET", bearer=None, body=None, content_type=None):
    headers = {}
    if bearer is not None:
        headers["Authorization"] = "Bearer " + bearer
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, headers=headers, data=body, method=method)
    try:
        with urllib.request.urlopen(req, timeout=12) as res:
            return res.status, res.read(), res.headers
    except urllib.error.HTTPError as error:
        return error.code, b"", error.headers


def check(result, status, label):
    if result[0] != status:
        raise AssertionError(f"{label}: expected {status}, got {result[0]}")
    return result[1]


def picture(width=1, height=1, noise=False):
    def chunk(name, payload):
        data = name + payload
        return struct.pack(">I", len(payload)) + data + struct.pack(">I", binascii.crc32(data))

    if noise:
        rng = random.Random(36)
        pixels = b"".join(b"\0" + rng.randbytes(width * 3) for _ in range(height))
    else:
        pixels = b"\0\x80\x91\xa2"
    return (b"\x89PNG\r\n\x1a\n" +
            chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


def create(base, auth, consent, image, seconds=3600):
    marker = secrets.token_hex(12)
    report = {"type": "SIGHTED", "species": "DOG", "sex": "UNKNOWN", "size": "Medium",
              "ageRange": "Adult", "colors": ["brown"], "description": "HM36 isolated synthetic report",
              "validUntil": (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(),
              "locality": "HM36-PILOT", "publishImage": consent}
    body = b"".join([
        f"--{marker}\r\nContent-Disposition: form-data; name=\"report\"; filename=\"report.json\"\r\n"
        "Content-Type: application/json\r\n\r\n".encode() + json.dumps(report).encode() + b"\r\n",
        f"--{marker}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"test.png\"\r\n"
        "Content-Type: image/png\r\n\r\n".encode() + image + b"\r\n",
        f"--{marker}--\r\n".encode(),
    ])
    blob = check(request(base + "/api/reports", "POST", auth, body,
                         f"multipart/form-data; boundary={marker}"), 201, "Create synthetic report")
    details = json.loads(blob)
    return details["id"], details["images"][0]["id"]


def photo_url(base, report, image):
    return f"{base}/api/reports/{report}/images/{image}"


def functional(bases, gateway):
    a, b = token("owner"), token("non-owner")
    first, other = bases[0], bases[-1]
    check(request(gateway + "/actuator/health"), 200, "Internal ALB health")
    private_report, private_photo = create(first, a, False, picture())
    private = photo_url(other, private_report, private_photo)
    types = [check(request(photo_url(base, private_report, private_photo), bearer=a),
                   200, "Owner private photo") for base in bases]
    if len(set(types)) != 1 or not types[0].startswith(b"\x89PNG"):
        raise AssertionError("Payload mismatch across replicas")
    check(request(private, bearer=b), 403, "Reject unrelated user")
    check(request(private), 401, "Reject anonymous private download")
    check(request(private + "/public-url"), 404, "Reject signing without consent")
    public_report, public_photo = create(other, a, True, picture(), 24)
    listing = json.loads(check(request(gateway + "/api/reports?page=0&size=40"),
                               200, "Public ALB list"))
    if not {private_report, public_report} <= {row["id"] for row in listing}:
        raise AssertionError("Reports not shared through ALB and replicas")
    public = photo_url(first, public_report, public_photo)
    sign = json.loads(check(request(public + "/public-url"), 200, "Consent-gated signing"))
    link = sign["url"]
    parsed = urllib.parse.urlsplit(link)
    lifetime = int(urllib.parse.parse_qs(parsed.query)["X-Amz-Expires"][0])
    if parsed.scheme != "https" or not re.fullmatch(
            r"hm36-qa-storage-poc-485209667102-[a-f0-9]{8}[.]s3[.]us-east-1[.]amazonaws[.]com",
            parsed.hostname or "") or not 0 < lifetime <= 24:
        raise AssertionError("Unexpected S3 signing boundary")
    status, data, headers = request(link)
    if status != 200 or not data.startswith(b"\x89PNG") or headers.get("Cache-Control") != "private, no-store":
        raise AssertionError("Signed download or cache policy incorrect")
    check(request(urllib.parse.urlunsplit(parsed._replace(query=""))), 403, "Reject unsigned download")
    check(request(link + "&hm36-tampered=true"), 403, "Reject manipulated signature")
    time.sleep(lifetime + 2)
    check(request(link), 403, "Reject expired signature")
    check(request(public + "/public-url"), 404, "Do not sign expired report")
    print(f"REPORTS_REAL_E2E replicas={len(bases)} authenticated_create=yes owner=yes nonowner=403 "
          "anonymous_private=401 consent_required=yes signed_s3=yes tamper=403 expiry=403", flush=True)


def load(base):
    sizes = []
    auth = token("load-owner")
    for width, height in ((512, 640), (1024, 1024)):
        image = picture(width, height, True)
        started = time.monotonic()
        report, photo = create(base, auth, False, image)
        check(request(photo_url(base, report, photo), bearer=auth), 200, "Representative owner download")
        sizes.append((len(image), round((time.monotonic() - started) * 1000)))
    def hit(_):
        started = time.monotonic()
        code, _, _ = request(base + "/api/reports?page=0&size=20")
        return code, (time.monotonic() - started) * 1000
    now = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as workers:
        results = list(workers.map(hit, range(120)))
    span = time.monotonic() - now
    ms = sorted(ms for _, ms in results)
    errors = sum(code != 200 for code, _ in results)
    print(f"REPORTS_LOAD private_create_download_bytes_ms={sizes} requests=120 failures={errors} "
          f"rate={120/span:.1f}/s p50={ms[59]:.1f}ms p95={ms[113]:.1f}ms", flush=True)
    if errors:
        raise AssertionError("Unexpected HTTP status during load")


if __name__ == "__main__":
    mode, alb, *ips = sys.argv[1:]
    if not re.fullmatch(r"internal-hm36-reports-storage-pilot-[a-z0-9.-]+", alb):
        raise SystemExit("Refusing to test non-pilot infrastructure")
    if not all(re.fullmatch(r"10\.10\.[0-9.]+", ip) for ip in ips):
        raise SystemExit("Refusing to test unrecognized addresses")
    base = "http://" + alb + ":8080"
    try:
        if mode == "functional" and ips:
            functional(["http://" + ip + ":8080" for ip in ips], base)
        elif mode == "load":
            load(base)
        else:
            raise AssertionError("Unknown probe mode")
    except AssertionError as error:
        raise SystemExit(str(error)) from None
    except Exception as error:
        raise SystemExit("Pilot probe failed: " + type(error).__name__) from None
