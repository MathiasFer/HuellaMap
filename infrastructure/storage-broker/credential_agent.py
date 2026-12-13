#!/usr/bin/env python3
"""Acquire only the scoped session; run under a separate service identity."""
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile
import time

from storage_scope import OBJECT_PREFIX, approved_bucket

from boto3 import Session
from botocore.config import Config
from botocore.credentials import InstanceMetadataProvider
from botocore.utils import InstanceMetadataFetcher

ROLE = "arn:aws:iam::485209667102:role/LabRole"
REGION = "us-east-1"
ACTIONS = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]


def issue(bucket, path):
    bucket = approved_bucket(bucket, os.environ.get("STORAGE_SCOPE", "pilot"))
    # No environment, shared profile, ECS task credential or web identity fallback.
    provider = InstanceMetadataProvider(iam_role_fetcher=InstanceMetadataFetcher(
        timeout=2, num_attempts=2, base_url="http://169.254.169.254/",
        config={"ec2_metadata_v1_disabled": True}, env={},
    ))
    base = provider.load()
    if base is None:
        raise RuntimeError("Unavailable instance identity")
    snapshot = base.get_frozen_credentials()
    resource = f"arn:aws:s3:::{bucket}/{OBJECT_PREFIX}*"
    policy = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ACTIONS, "Resource": resource},
        {"Effect": "Deny", "NotAction": ACTIONS, "Resource": "*"},
        {"Effect": "Deny", "Action": ACTIONS, "NotResource": resource},
    ]}
    with closing(Session().client("sts", region_name=REGION,
                          endpoint_url="https://sts.us-east-1.amazonaws.com",
                          aws_access_key_id=snapshot.access_key,
                          aws_secret_access_key=snapshot.secret_key,
                          aws_session_token=snapshot.token,
                          config=Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 2}))) as sts:
        session = sts.assume_role(RoleArn=ROLE, RoleSessionName="hm36-storage-sdk",
                                  Policy=json.dumps(policy), DurationSeconds=900)["Credentials"]
    session["Expiration"] = session["Expiration"].isoformat()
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
