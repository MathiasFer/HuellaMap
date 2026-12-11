"""Keep the S3 worker and STS issuer aligned on an explicit storage boundary."""

import re

QA_BUCKET = "huellamap-reports-qa-485209667102"
OBJECT_PREFIX = "report-images/"
PILOT = re.compile(r"hm36-qa-storage-poc-485209667102-[0-9a-f]{8}")


def approved_bucket(bucket, scope):
    if scope == "pilot" and PILOT.fullmatch(bucket):
        return bucket
    if scope == "qa-live" and bucket == QA_BUCKET:
        return bucket
    raise ValueError("Unexpected storage bucket or scope")
