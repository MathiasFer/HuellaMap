from ..ports import PermanentFailure, TransientFailure

MAX_BYTES = 5_242_880


class S3Images:
    """Only reads. The message already limits the names to `raw-posts/`."""

    def __init__(self, client, bucket: str):
        self._client, self._bucket = client, bucket

    def read(self, key):
        from botocore.exceptions import BotoCoreError, ClientError
        try:
            answer = self._client.get_object(Bucket=self._bucket, Key=key)
            if answer["ContentLength"] > MAX_BYTES:
                raise PermanentFailure("image_too_large")
            return answer["Body"].read()
        except ClientError as error:
            if error.response["Error"]["Code"] in ("NoSuchKey", "404"):
                raise PermanentFailure("image_missing") from None
            raise TransientFailure("storage_unavailable") from None
        except BotoCoreError:
            raise TransientFailure("storage_unavailable") from None
