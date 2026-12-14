#!/usr/bin/env python3
"""Acquire the dedicated instance identity through IMDS only."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import time

from storage_scope import approved_bucket

from botocore.credentials import InstanceMetadataProvider
from botocore.utils import InstanceMetadataFetcher


def issue(bucket, path):
    approved_bucket(bucket)
    # No environment, shared profile, ECS task credential or web identity fallback.
    provider = InstanceMetadataProvider(iam_role_fetcher=InstanceMetadataFetcher(
        timeout=2, num_attempts=2, base_url="http://169.254.169.254/",
        config={"ec2_metadata_v1_disabled": True}, env={},
    ))
    base = provider.load()
    if base is None:
        raise RuntimeError("Unavailable instance identity")
    snapshot = base.get_frozen_credentials()
    session = {
        "AccessKeyId": snapshot.access_key,
        "SecretAccessKey": snapshot.secret_key,
        "SessionToken": snapshot.token,
        "Expiration": (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat(),
    }
    descriptor, pending = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as stream:
            json.dump(session, stream)
            os.fchmod(stream.fileno(), 0o640)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, path)
    finally:
        Path(pending).unlink(missing_ok=True)


if __name__ == "__main__":
    credentials = Path("/run/hm36-storage-credentials/session.json")
    while True:
        try:
            issue(os.environ["STORAGE_BUCKET"], credentials)
        except Exception:
            print("Scoped storage session refresh failed.", flush=True)
            time.sleep(15)
        else:
            time.sleep(300)
