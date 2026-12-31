"""Exercise approved archive reuse and partial candidate selection without Docker or AWS."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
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

    def verify(self, names, jobs):
        candidate = {"images": dict.fromkeys(names, {}), "tree": "a" * 40, "head_sha": "b" * 40}
        with patch.object(evidence, "verify_archives", return_value=candidate):
            return evidence.verify_run(Path("candidate"), [{"jobs": jobs}], 1, "a" * 40, "b" * 40)

    def test_new_services_need_their_own_evidence_in_the_same_attempt(self):
        def job(name, **changes):
            steps = [{"name": evidence.EXTENDED_STEPS[name], "conclusion": "success"}] if name in evidence.EXTENDED_STEPS else []
            return {"name": name, "status": "completed", "conclusion": "success", "run_attempt": 1, "steps": steps, **changes}

        core = [job(name, steps=[]) for name in evidence.REQUIRED_JOBS]
        nine = (*evidence.SERVICES, *evidence.EXTENDED)
        jobs = [job(name) for name in (*evidence.REQUIRED_JOBS, *evidence.EXTENDED_JOBS)]
        self.assertEqual(len(evidence.EXTENDED_JOBS), 10)
        self.verify(evidence.SERVICES, core)
        self.verify(nine, jobs)
        with self.assertRaisesRegex(ValueError, "the nine services"):
            self.verify((*evidence.SERVICES, "map-service"), jobs)
        with self.assertRaisesRegex(ValueError, "Missing or unsuccessful"):
            self.verify(nine, jobs[:4])
        for name in evidence.EXTENDED_JOBS:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "Missing or unsuccessful"):
                self.verify(nine, [item if item["name"] != name else job(name, conclusion="failure") for item in jobs])
            with self.assertRaisesRegex(ValueError, "Missing or unsuccessful"):
                self.verify(nine, [item if item["name"] != name else job(name, run_attempt=2) for item in jobs])
        for name, step in evidence.EXTENDED_STEPS.items():
            for steps in ([], [{"name": step, "conclusion": "skipped"}]):
                with self.subTest(name=name, steps=steps), self.assertRaisesRegex(ValueError, "did not exercise"):
                    self.verify(nine, [item if item["name"] != name else job(name, steps=steps) for item in jobs])

    def test_the_workflow_has_the_jobs_and_steps_that_the_evidence_requires(self):
        workflow = (ROOT / ".github/workflows/qa-candidate.yml").read_text(encoding="utf-8")
        for name in evidence.EXTENDED_STEPS.values():
            self.assertEqual(workflow.count(f"- name: {name}\n        if: github.base_ref == 'qa'\n"), 1)
        self.assertIn("name: New service tests (${{ matrix.category }}, ${{ matrix.service }})", workflow)
        matrix = re.search(r"category: \[(.+)\]\n\s+service: \[(.+)\]", workflow)
        jobs = {f"New service tests ({category}, {service})" for category in matrix[1].split(", ") for service in matrix[2].split(", ")}
        self.assertEqual(jobs, set(evidence.EXTENDED_JOBS))
        extensions = re.search(r"CANDIDATE_EXTENSIONS='(.+)'", workflow)
        self.assertEqual(set(json.loads(extensions[1])), evidence.EXTENDED)

    def test_a_change_in_one_new_service_builds_only_that_service(self):
        for service in (*images.SERVICES, *images.EXTENDED):
            context = Path("services") / service
            context.mkdir(exist_ok=True)
            (context / "Dockerfile").write_text("FROM example@sha256:" + "f" * 64 + "\n", encoding="utf-8")
        versions = {}

        def git_tree(*args):
            return "\0".join(args).encode() + b"".join(value for name, value in versions.items() if any(name in item for item in args))

        def docker(command, **_kwargs):
            self.commands.append(command)
            if command[1] == "save":
                service = Path(command[3]).stem
                Path(command[3]).write_bytes(service.encode() + versions.get(service, b""))

        def build(output, *approved):
            self.commands.clear()
            with patch.object(images.sys, "argv", ["build", output, *approved]):
                images.main()
            built = {Path(command[-1]).name for command in self.commands if command[1] == "build"}
            archives = {path.stem: hashlib.sha256(path.read_bytes()).hexdigest() for path in Path(output, "images").iterdir()}
            keys = json.loads(Path(output, "build-inputs.json").read_text())
            raw = json.dumps({"images": {name: {"build_inputs_sha256": keys[name], "archive_sha256": digest}
                                         for name, digest in archives.items()}}).encode()
            Path(output, "candidate.json").write_bytes(raw)
            os.environ["APPROVED_CANDIDATE_SHA256"] = hashlib.sha256(raw).hexdigest()
            return built, archives

        with patch.object(images, "git", side_effect=git_tree), patch.object(images.subprocess, "run", side_effect=docker), patch.dict(
                os.environ, {"GITHUB_SHA": "a" * 40, "PROJECTION_RDS_CA_SHA256": "c" * 64, "CANDIDATE_EXTENSIONS": json.dumps(images.EXTENDED)}):
            built, archives = build("candidate-0")
            self.assertEqual(built, {*images.SERVICES, *images.EXTENDED})
            for index, service in enumerate(images.EXTENDED, 1):
                versions[service] = b"changed"
                built, current = build(f"candidate-{index}", f"candidate-{index - 1}")
                # The tag, and with it the digest of the registry, comes from the archive.
                self.assertEqual((built, {name for name in current if current[name] != archives[name]}), ({service}, {service}))
                archives = current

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

    def test_the_load_starts_every_service_that_the_gateway_names(self):
        # The profile of Analytics stops the others, and nginx does not start if one of its names is missing.
        gateway = (ROOT / "scripts/candidate-stack.sh").read_text(encoding="utf-8")
        load = (ROOT / "tests/load/new-services.sh").read_text(encoding="utf-8")
        started = {name for line in load.split("stack restart gateway")[0].splitlines() if line.startswith("stack start ")
                   for name in line.split()}
        # The profile of Analytics needs Identity, so it never stops it.
        named = set(re.findall(r"proxy_pass http://([a-z-]+):8080", gateway)) - {"identity-service"}
        self.assertIn("scraper-service", named)
        self.assertEqual(named - started, set())
        # Analytics was already measured. The rest answers until the end: the last load asks the Scraper for a collection.
        after = load.split("stack restart gateway")[1]
        stopped = {name for line in after.splitlines() if line.startswith("stack stop ") for name in line.split() if name in named}
        self.assertEqual(stopped, {"analytics-service"})


if __name__ == "__main__":
    unittest.main()
