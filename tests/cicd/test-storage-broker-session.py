"""The broker must only hold a session limited to the photo prefix, never the role of its host."""
import importlib.util
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

BROKER = Path(__file__).resolve().parents[2] / "infrastructure/storage-broker"
ROLE = "arn:aws:iam::111111111111:role/LabRole"


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.sts = MagicMock()
        self.sts.assume_role.return_value = {"Credentials": {
            "AccessKeyId": "scoped", "SecretAccessKey": "s", "SessionToken": "t", "Expiration": datetime.now(timezone.utc)}}
        host = SimpleNamespace(get_frozen_credentials=lambda: SimpleNamespace(access_key="host", secret_key="h", token="h"))
        modules = {name: ModuleType(name) for name in ("boto3", "botocore", "botocore.config", "botocore.credentials", "botocore.utils")}
        modules["boto3"].Session = lambda: SimpleNamespace(client=lambda *_, **__: self.sts)
        modules["botocore.config"].Config = MagicMock()
        modules["botocore.credentials"].InstanceMetadataProvider = lambda **_: SimpleNamespace(load=lambda: host)
        modules["botocore.utils"].InstanceMetadataFetcher = MagicMock()
        environment = {"STORAGE_BUCKET": "photos", "STORAGE_ROLE_ARN": ROLE, "AWS_REGION": "us-east-1"}
        for context in (patch.dict(sys.modules, modules), patch.dict(os.environ, environment),
                        patch.object(sys, "path", [str(BROKER), *sys.path]), patch.object(os, "fchmod", create=True)):
            context.start()
            self.addCleanup(context.stop)
        sys.modules.pop("storage_scope", None)
        spec = importlib.util.spec_from_file_location("credential_agent", BROKER / "credential_agent.py")
        self.agent = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.agent)

    def test_session_is_limited_to_the_photo_prefix(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "session.json"
            self.agent.issue("photos", path)
            self.assertEqual(json.loads(path.read_text())["AccessKeyId"], "scoped")
        request = self.sts.assume_role.call_args.kwargs
        self.assertEqual((request["RoleArn"], request["DurationSeconds"]), (ROLE, 900))
        statements = json.loads(request["Policy"])["Statement"]
        self.assertEqual([item for item in statements if item["Effect"] == "Allow"], [{
            "Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
            "Resource": "arn:aws:s3:::photos/report-images/*"}])

    def test_rejects_another_bucket(self):
        with self.assertRaises(ValueError):
            self.agent.issue("other", Path("unused"))
        self.sts.assume_role.assert_not_called()


if __name__ == "__main__":
    unittest.main()
