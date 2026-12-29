"""Where the photos come from. Both only read."""
from urllib.parse import urlsplit

import httpx

from ..ports import TransientFailure

MAX_BYTES = 5_242_880


class S3Images:
    """The clean photos of the Scraper."""

    def __init__(self, client, bucket: str):
        self._client, self._bucket = client, bucket

    def read(self, key):
        from botocore.exceptions import BotoCoreError, ClientError
        try:
            answer = self._client.get_object(Bucket=self._bucket, Key=key)
            return answer["Body"].read() if answer["ContentLength"] <= MAX_BYTES else None
        except ClientError as error:
            if error.response["Error"]["Code"] in ("NoSuchKey", "404"):
                return None
            raise TransientFailure("storage_unavailable") from None
        except BotoCoreError:
            raise TransientFailure("storage_unavailable") from None


def _ask(client: httpx.Client, url: str, **options) -> httpx.Response | None:
    try:
        response = client.get(url, timeout=15, **options)
    except httpx.HTTPError:
        raise TransientFailure("reports_unavailable") from None
    if response.status_code in (400, 403, 404, 410):
        return None
    if response.status_code != 200:
        raise TransientFailure(f"reports_{response.status_code}")
    return response


class ReportImages:
    """The photos that a person chose to publish, by the public endpoint of Reports. It needs no credential."""

    def __init__(self, reports_url: str, image_hosts: tuple[str, ...], client: httpx.Client | None = None):
        self._base, self._hosts, self._client = reports_url.rstrip("/"), image_hosts, client or httpx.Client(follow_redirects=False)

    def read(self, report_id, image_id):
        access = _ask(self._client, f"{self._base}/api/reports/{report_id}/images/{image_id}/public-url")
        if access is None:
            return None
        try:
            url = access.json()["url"]
            parts = urlsplit(url)
        except (ValueError, LookupError, TypeError):
            raise TransientFailure("invalid_reports_response") from None
        if parts.scheme not in ("https", "http") or parts.hostname not in self._hosts:
            raise TransientFailure("image_host_not_allowed")
        image = _ask(self._client, url)
        return image.content if image is not None and 0 < len(image.content) <= MAX_BYTES else None


class ReportsGeocoder:
    """The place search that Reports already has. A place with distant results is ambiguous, and nobody guesses."""

    def __init__(self, reports_url: str, context: str, client: httpx.Client | None = None):
        self._url, self._context = f"{reports_url.rstrip('/')}/api/geocoding/search", context
        self._client = client or httpx.Client(follow_redirects=False)

    def locate(self, place):
        response = _ask(self._client, self._url, params={"q": f"{place}, {self._context}"[:200], "limit": 3})
        try:
            points = [(float(row["latitude"]), float(row["longitude"])) for row in response.json()] if response else []
        except (ValueError, LookupError, TypeError):
            raise TransientFailure("invalid_geocoding_response") from None
        if not points or any(abs(a - points[0][0]) > 0.05 or abs(b - points[0][1]) > 0.05 for a, b in points):
            return None
        return points[0]
