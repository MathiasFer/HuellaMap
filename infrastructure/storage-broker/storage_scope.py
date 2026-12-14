"""Keep the S3 worker, credential agent and IAM policy on one storage boundary."""

import os
import re

_BUCKET = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
_PREFIX = re.compile(r"^[a-z0-9][a-z0-9/_-]*/$")
OBJECT_PREFIX = os.environ.get("STORAGE_PREFIX", "report-images/")
if not _PREFIX.fullmatch(OBJECT_PREFIX) or ".." in OBJECT_PREFIX:
    raise ValueError("Invalid storage object prefix")


def approved_bucket(bucket):
    expected = os.environ.get("STORAGE_BUCKET", "")
    if not _BUCKET.fullmatch(bucket) or bucket != expected:
        raise ValueError("Unexpected storage bucket")
    return bucket
