"""Lambda for the uploads to `incoming/`. It uses the same cleaning as the scraper, and is not deployed: see HM-68.

`incoming/<name>` gives `raw-posts/<sha256>.jpg` and, last, `image-results/<sha256 of the name>.json`. The result is the proof that
the work is complete, so an event that arrives twice does nothing the second time.
"""
import hashlib
import json
import logging
import os
from urllib.parse import unquote_plus

from huellamap_scraper import image_safety

log = logging.getLogger(__name__)
INPUT, OUTPUT, RESULTS = "incoming/", "raw-posts/", "image-results/"
_client = None


def _s3():
    global _client
    if _client is None:
        import boto3
        _client = boto3.client("s3", endpoint_url=os.environ.get("S3_ENDPOINT_URL") or None)
    return _client


def _missing(error) -> bool:
    return getattr(error, "response", {}).get("Error", {}).get("Code") in ("NoSuchKey", "404", "NotFound")


def _previous(s3, bucket: str, name: str) -> dict | None:
    try:
        return json.loads(s3.get_object(Bucket=bucket, Key=name)["Body"].read())
    except s3.exceptions.ClientError as error:
        if _missing(error):
            return None
        raise


def process(s3, bucket: str, key: str) -> str:
    if not key.startswith(INPUT) or key == INPUT:
        return "IGNORED"  # its own output must never start it again
    try:
        source = s3.get_object(Bucket=bucket, Key=key)
    except s3.exceptions.ClientError as error:
        if _missing(error):
            return "MISSING"
        raise
    name = f"{RESULTS}{hashlib.sha256(key.encode()).hexdigest()}.json"
    version = {"sourceETag": source["ETag"].strip('"'), "pipelineVersion": image_safety.VERSION}
    previous = _previous(s3, bucket, name)
    if previous and all(previous.get(field) == value for field, value in version.items()):
        return "DUPLICATE"
    try:
        if source["ContentLength"] > image_safety.MAX_INPUT_BYTES:
            raise image_safety.UnsafeImage("empty_or_too_large")
        content = source["Body"].read()
        image = image_safety.clean(content)
        output = f"{OUTPUT}{image.sha256}.jpg"
        s3.put_object(Bucket=bucket, Key=output, Body=image.content, ContentType=image.content_type)
        result = {"status": "READY", "sourceSha256": hashlib.sha256(content).hexdigest(), "objectKey": output, "sha256": image.sha256,
                  "sizeBytes": len(image.content), "contentType": image.content_type, "width": image.width, "height": image.height}
    except image_safety.UnsafeImage as reason:
        result = {"status": "REJECTED", "reason": str(reason)}
    s3.put_object(Bucket=bucket, Key=name, Body=json.dumps({**version, **result}).encode(), ContentType="application/json")
    return result["status"]


def handler(event, context, s3=None) -> dict:
    """An invalid image is a result, not an error. A failure of S3 raises after the other records, so Lambda tries again."""
    s3, counts, failures = s3 or _s3(), {}, 0
    for record in event.get("Records", []):
        try:
            place = record["s3"]
            status = process(s3, place["bucket"]["name"], unquote_plus(place["object"]["key"]))
        except Exception as error:
            failures += 1
            log.error("Image not processed: %s", type(error).__name__)
            continue
        counts[status] = counts.get(status, 0) + 1
    if failures:
        raise RuntimeError(f"{failures} images were not processed")
    return counts
