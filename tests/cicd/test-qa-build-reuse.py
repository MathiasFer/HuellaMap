"""Exercise approved archive reuse and partial candidate selection without Docker or AWS."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("candidate_images", ROOT / "scripts/candidate-images.py")
images = importlib.util.module_from_spec(spec)
spec.loader.exec_module(images)
spec = importlib.util.spec_from_file_location("candidate_evidence", ROOT / "scripts/candidate-evidence.py")
evidence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evidence)



class ReuseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        previous = Path.cwd()
        self.addCleanup(os.chdir, previous)
        os.chdir(self.root)
        root = Path("services/identity-service")
        root.mkdir(parents=True)
        (root / "Dockerfile").write_text("FROM example@sha256:" + "f" * 64 + "\n", encoding="utf-8")
        self.commands = []

    def test_identity_only_candidate_and_approved_reuse(self):
        def run(command, **_kwargs):
            self.commands.append(command)
            if command[1] == "save":
                Path(command[3]).write_bytes(b"immutable image")

        with patch.object(images, "git", return_value=b"identity tree"), patch.object(images.subprocess, "run", side_effect=run):
            with patch.dict(os.environ, {"GITHUB_SHA": "a" * 40}), patch.object(images.sys, "argv", ["build", "first"]):
                images.main()
            self.assertEqual([command[1] for command in self.commands], ["build", "save"])
            fingerprints = json.loads(Path("first/build-inputs.json").read_text())
            self.assertEqual(set(fingerprints), {"identity-service"})
            candidate = json.dumps({"images": {"identity-service": {
                "build_inputs_sha256": fingerprints["identity-service"],
                "archive_sha256": hashlib.sha256(b"immutable image").hexdigest(),
            }}}).encode()
            Path("first/candidate.json").write_bytes(candidate)
            with patch.dict(os.environ, {"APPROVED_CANDIDATE_SHA256": hashlib.sha256(candidate).hexdigest()}):
                self.commands.clear()
                with patch.object(images.sys, "argv", ["build", "second", "first"]):
                    images.main()
                self.assertFalse(self.commands)
                self.assertEqual(Path("second/images/identity-service.tar").read_bytes(), b"immutable image")
                Path("first/images/identity-service.tar").write_bytes(b"corrupt")
                with patch.object(images.sys, "argv", ["build", "third", "first"]), self.assertRaisesRegex(ValueError, "integrity"):
                    images.main()

    def test_extended_service_tracks_python_inputs_and_reuses_only_unchanged_archives(self):
        context = Path("services/scraper-service")
        context.mkdir()
        (context / "Dockerfile").write_text("FROM example@sha256:" + "f" * 64 + "\n", encoding="utf-8")
        source = b"scraper-v1"

        def tracked(*args):
            if "services/scraper-service/pyproject.toml" in args:
                self.assertNotIn("services/scraper-service/tests", args)
                return source
            return b"identity"

        def docker(command, **_kwargs):
            self.commands.append(command)
            if command[1] == "save":
                Path(command[3]).write_bytes(command[-1].encode())

        with (patch.dict(os.environ, {"GITHUB_SHA": "a" * 40, "CANDIDATE_EXTENSIONS": '["scraper-service"]'}),
              patch.object(images, "git", side_effect=tracked),
              patch.object(images.subprocess, "run", side_effect=docker)):
            with patch.object(images.sys, "argv", ["images", "first"]):
                images.main()
            keys = json.loads(Path("first/build-inputs.json").read_text())
            entries = {name: {"build_inputs_sha256": key, "archive_sha256": hashlib.sha256(
                Path("first/images", name + ".tar").read_bytes()).hexdigest()} for name, key in keys.items()}
            manifest = json.dumps({"images": entries}).encode()
            Path("first/candidate.json").write_bytes(manifest)
            source = b"scraper-changed"
            self.commands.clear()
            with (patch.dict(os.environ, {"APPROVED_CANDIDATE_SHA256": hashlib.sha256(manifest).hexdigest()}),
                  patch.object(images.sys, "argv", ["images", "second", "first"])):
                images.main()
            self.assertEqual([cmd[1] for cmd in self.commands], ["build", "save"])
            self.assertEqual(Path("second/images/identity-service.tar").read_bytes(),
                             Path("first/images/identity-service.tar").read_bytes())

    def test_config_digest_is_verified_from_archive_bytes(self):
        config = b'{"architecture":"amd64"}'
        digest = hashlib.sha256(config).hexdigest()
        archive = Path("scraper.tar")

        def write(members):
            with tarfile.open(archive, "w") as tar:
                for member, data in members.items():
                    entry = tarfile.TarInfo(member)
                    entry.size = len(data)
                    tar.addfile(entry, io.BytesIO(data))

        for name in (f"{digest}.json", f"blobs/sha256/{digest}"):
            with self.subTest(config_path=name):
                metadata = json.dumps([{"Config": name}]).encode()
                write({name: config, "manifest.json": metadata})
                self.assertEqual(evidence.image_id(archive), "sha256:" + digest)
                write({name: config + b" ", "manifest.json": metadata})
                with self.assertRaisesRegex(ValueError, "config does not match"):
                    evidence.image_id(archive)

        config_desc = {"digest": "sha256:" + digest, "size": len(config)}
        manifest = json.dumps({"config": config_desc}).encode()
        manifest_digest = hashlib.sha256(manifest).hexdigest()
        manifest_desc = {"digest": "sha256:" + manifest_digest, "size": len(manifest)}
        members = {
            "index.json": json.dumps({"manifests": [manifest_desc]}).encode(),
            f"blobs/sha256/{manifest_digest}": manifest,
            f"blobs/sha256/{digest}": config,
        }
        write(members)
        self.assertEqual(evidence.image_id(archive), "sha256:" + digest)
        write({**members, f"blobs/sha256/{digest}": b"x" + config[1:]})
        with self.assertRaisesRegex(ValueError, "OCI blob does not match"):
            evidence.image_id(archive)

    def test_existing_gate_success_cannot_approve_extended_artifacts(self):
        candidate = {"images": {"identity-service": {}, "scraper-service": {}}, "tree": "a" * 40, "head_sha": "b" * 40}
        jobs = [{"jobs": [{"name": name, "status": "completed", "conclusion": "success", "run_attempt": 1}
                         for name in evidence.REQUIRED_JOBS]}]
        with patch.object(evidence, "verify_archives", return_value=candidate):
            with self.assertRaisesRegex(ValueError, "Load and End-to-End"):
                evidence.verify_run(Path("candidate"), jobs, 1, "a" * 40, "b" * 40)

    def test_ci_only_refuses_to_build_without_approved_provenance(self):
        with patch.object(images, "git", return_value=b"identity tree"), patch.dict(os.environ, {"REUSE_ONLY": "true"}):
            with patch.object(images.sys, "argv", ["build", "out"]), patch.object(images.subprocess, "run") as build:
                with self.assertRaisesRegex(ValueError, "cannot rebuild"):
                    images.main()
                build.assert_not_called()

    def test_ci_only_reuses_four_images_and_reports_change_rebuilds_only_reports(self):
        for service in images.SERVICES:
            context = Path("services") / service
            context.mkdir(exist_ok=True)
            (context / "Dockerfile").write_text("FROM example@sha256:" + "f" * 64 + "\n", encoding="utf-8")

        reports = b"reports-v1"
        webhook = b"webhook-v1"
        event_contract = b"events-v1"

        def git_tree(*args):
            if "contracts/events/reports/webhook" in args:
                return webhook + event_contract
            if "contracts/events/reports/v2" in args:
                return event_contract
            if any(path.startswith("services/reports-service/") for path in args):
                return reports
            return "\0".join(args).encode()

        def docker(command, **_kwargs):
            self.commands.append(command)
            if command[1] == "save":
                Path(command[3]).write_bytes(command[4].encode())

        def build(output, approved=None, reuse_only="false"):
            with patch.dict(os.environ, {"REUSE_ONLY": reuse_only}), patch.object(
                images.sys, "argv", ["build", output, *([approved] if approved else [])]
            ):
                images.main()

        with patch.object(images, "git", side_effect=git_tree), patch.object(
            images.subprocess, "run", side_effect=docker
        ), patch.dict(os.environ, {"GITHUB_SHA": "a" * 40, "PROJECTION_RDS_CA_SHA256": "c" * 64}):
            build("seed")
            self.assertEqual(sum(cmd[1] == "build" for cmd in self.commands), 4)
            seed = Path("seed")
            fingerprints = json.loads((seed / "build-inputs.json").read_text())
            evidence = json.dumps({"images": {
                service: {
                    "build_inputs_sha256": key,
                    "archive_sha256": hashlib.sha256((seed / "images" / f"{service}.tar").read_bytes()).hexdigest(),
                }
                for service, key in fingerprints.items()
            }}).encode()
            (seed / "candidate.json").write_bytes(evidence)
            with patch.dict(os.environ, {"APPROVED_CANDIDATE_SHA256": hashlib.sha256(evidence).hexdigest()}):
                self.commands.clear()
                build("ci-only", "seed", reuse_only="true")
                self.assertFalse(self.commands)
                reports = b"reports-v2"
                build("reports", "seed")
                self.assertEqual([cmd[1] for cmd in self.commands], ["build", "save"])
                self.assertEqual(Path(self.commands[0][-1]).name, "reports-service")
                self.commands.clear()
                reports = b"reports-v1"
                webhook = b"webhook-v2"
                build("webhook", "seed")
                self.assertEqual([cmd[1] for cmd in self.commands], ["build", "save"])
                self.assertEqual(Path(self.commands[0][-1]).name, "reports-service")
                self.commands.clear()
                webhook = b"webhook-v1"
                event_contract = b"events-v2"
                build("event-contract", "seed")
                self.assertEqual({Path(cmd[-1]).name for cmd in self.commands if cmd[1] == "build"},
                                 {"reports-service", "search-service", "analytics-service"})
            with patch.dict(os.environ, {"APPROVED_CANDIDATE_SHA256": "0" * 64}):
                with self.assertRaisesRegex(ValueError, "checksum"):
                    build("invalid", "seed")

    def test_fingerprint_binds_base_and_build_arguments(self):
        context = Path("services/identity-service")
        with patch.object(images, "git", return_value=b"identity tree"):
            original = images.fingerprint(context, "FROM original", {})
            self.assertNotEqual(original, images.fingerprint(context, "FROM other", {}))
            self.assertNotEqual(original, images.fingerprint(context, "FROM original", {"ARG": "changed"}))


class CandidateStackTests(unittest.TestCase):
    def test_the_candidate_accepts_the_same_tokens_as_aws(self):
        """Without this setting Analytics also accepts tokens for Reports, and the web never asks to confirm the access."""
        module = (ROOT / "infrastructure/terraform/modules/projection-ecs/main.tf").read_text(encoding="utf-8")
        # Map keeps the audiences of its own default. Its API is public.
        self.assertRegex(module, r'OIDC_AUDIENCES\s+= var\.service == "map" \? "map-service,reports-service" : "\$\{var\.service\}-service"')
        compose = (ROOT / "tests/ephemeral/compose.yaml").read_text(encoding="utf-8")
        for service in ("search", "analytics"):
            block = compose.split(f"\n  {service}-service:\n", 1)[1].split("\n\n", 1)[0]
            self.assertIn(f"\n      OIDC_AUDIENCES: {service}-service\n", block)


if __name__ == "__main__":
    unittest.main()
