"""S3 or any compatible storage. The object name is the hash of its content, so a retry writes the same object."""
import hashlib
from collections.abc import Callable

from ...domain.models import StoredImage

PREFIX = "raw-posts/"


class S3ImageStorage:
    def __init__(self, client, bucket: str, find: Callable[[str], StoredImage | None]):
        self._client, self._bucket, self.find = client, bucket, find

    def save(self, key: str, content: bytes) -> StoredImage:
        digest = hashlib.sha256(content).hexdigest()
        name = f"{PREFIX}{digest}.jpg"
        self._client.put_object(Bucket=self._bucket, Key=name, Body=content, ContentType="image/jpeg")
        return StoredImage(name, digest, len(content))
