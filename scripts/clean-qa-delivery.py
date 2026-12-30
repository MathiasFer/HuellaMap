"""Stage reviewed archives for clean QA and prepare its Terraform inputs."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile

import clean_account
import deployment_target
import web_image


def tf_inputs(target, raw, environment="qa"):
    values = json.loads(raw)
    if environment == "qa":
        if not isinstance(values.get(clean_account.SEPARATED), dict):
            raise ValueError("Clean QA tfvars are from before the separation: use the output of clean_account.py inputs")
        values = values[clean_account.SEPARATED]
    if (values.get("expected_account_id"), values.get("environment"), values.get("aws_region"),
            values.get("project_name")) != (target["account_id"], environment, "us-east-1", "huellamap"):
        raise ValueError("Clean tfvars must match the reviewed QA account, project and region")
    if values.get("identity_ecs", {}).get("hostname") != target["public_host"]:
        raise ValueError("Clean tfvars must use the reviewed QA hostname")
    if environment == "qa" and not values.get("persistent"):
        # Without it Terraform would plan a second network, registry and data volume.
        raise ValueError("Clean QA tfvars need the persistent resources: use the output of clean_account.py inputs")
    if "release_images" in values:
        raise ValueError("Image inputs must come exclusively from the reviewed release manifest")
    return values


def inputs_hash(values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def prepare(directory, environment="qa"):
    target = deployment_target.load(environment)
    if target["stack"] != "clean-platform":
        raise ValueError("Expected the reviewed clean platform target")
    values = tf_inputs(target, os.environ[f"{environment.upper()}_CLEAN_TFVARS_JSON"], environment)
    account = clean_account.Account(environment, target["account_id"])
    directory = Path(directory)
    manifest = json.loads((directory / "release.json").read_text(encoding="utf-8"))
    if manifest.get("deployment_target") != target or manifest.get("terraform_inputs_sha256") != inputs_hash(values):
        raise ValueError("Manifest was staged for a different deployment target or Terraform configuration")
    clean_account.private_file(directory / "clean.tfvars.json", json.dumps(values).encode())
    backend = {"bucket": account.state_bucket, "key": clean_account.platform_key(environment, environment == "qa"), "region": account.region,
               "encrypt": True, "use_lockfile": True, "allowed_account_ids": [account.account]}
    clean_account.private_file(directory / "clean.backend.hcl", "".join(f"{key} = {json.dumps(value)}\n" for key, value in backend.items()).encode())


def bind_production(source, output):
    target = deployment_target.load("prod")
    qa = deployment_target.load("qa")
    raw = Path(source).read_bytes()
    manifest = json.loads(raw)
    if (target["stack"] != "clean-platform" or qa["stack"] != "clean-platform"
            or manifest.get("environment") != "qa" or manifest.get("deployment_target") != qa
            or manifest.get("validated") is not True
            or {key for key in ("unit", "functional", "load", "e2e")
                if manifest.get("quality_gates", {}).get(key) == "passed"} != {"unit", "functional", "load", "e2e"}):
        raise ValueError("Production requires the verified clean QA seal")
    entries = manifest["services"] + manifest["projections"] + [manifest["web"]]
    if (sorted(entry["name"] for entry in entries) != sorted((*clean_account.SERVICES, "web"))
            or any(entry["repository"] != f"huellamap/{entry['name']}"
                   or not re.fullmatch(r"sha256:[a-f0-9]{64}", entry["digest"]) for entry in entries)):
        raise ValueError("Incomplete or mutable clean PROD candidate")
    values = tf_inputs(target, os.environ["PROD_CLEAN_TFVARS_JSON"], "prod")
    manifest.update(environment="prod", deployment_target=target, validated=False, validated_at=None,
                    terraform_inputs_sha256=inputs_hash(values), qa_evidence_sha256=hashlib.sha256(raw).hexdigest())
    Path(output).write_text(json.dumps(manifest), encoding="utf-8")


def packaged_web_matches(release, image):
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        expected, actual = root / "expected", root / "actual"
        expected.mkdir()
        actual.mkdir()
        with tarfile.open(release / "frontend.tgz") as bundle:
            bundle.extractall(expected, filter="data")
        clean_account.execute(["docker", "pull", "--platform", "linux/amd64", image])
        container = clean_account.execute(["docker", "create", image]).stdout.decode().strip()
        try:
            clean_account.execute(["docker", "cp", f"{container}:/usr/share/nginx/html/.", str(actual)])
            clean_account.execute(["docker", "cp", f"{container}:/etc/nginx/templates/default.conf.template",
                                   str(root / "template")])
        finally:
            clean_account.execute(["docker", "rm", "-v", container])
        def contents(folder):
            return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}
        files = contents(actual)
        if Path("50x.html") not in contents(expected):
            files.pop(Path("50x.html"), None)  # The pinned nginx base includes this default error page.
        if files != contents(expected) or (root / "template").read_bytes() != (
                web_image.SOURCE / "default.conf.template").read_bytes():
            raise ValueError("Web image does not contain the approved bundle and proxy template")


def active():
    target = deployment_target.load("qa")
    account = clean_account.Account("qa", target["account_id"])
    if target["stack"] != "clean-platform" or account.aws("sts", "get-caller-identity")["Account"] != account.account:
        raise ValueError("Unexpected QA target")
    result = subprocess.run(["aws", "--region", account.region, "ssm", "get-parameter",
                             "--name", "/huellamap/qa/app/releases/active", "--query", "Parameter.Value",
                             "--output", "text"], capture_output=True, text=True)
    if result.returncode:
        if "(ParameterNotFound) when calling the GetParameter operation" in result.stderr:
            return ""
        raise ValueError("Cannot read the active clean QA release pointer")
    value = result.stdout.strip()
    if not re.fullmatch(r"qa-[0-9a-f]{12}-[1-9][0-9]*-[1-9][0-9]*", value):
        raise ValueError("Invalid active QA pointer")
    return value


def tag_candidate_image(archive, service, ref):
    result = clean_account.execute(["docker", "load", "-i", str(archive)])
    # A containerd image store may not resolve the archive config digest as a local image reference.
    loaded = re.findall(r"^Loaded image: (.+)$", result.stdout.decode(), flags=re.MULTILINE)
    if len(loaded) != 1 or not re.fullmatch(rf"huellamap-candidate/{re.escape(service)}:[a-f0-9]{{40}}", loaded[0]):
        raise ValueError(f"Docker did not load one named candidate image for {service}")
    clean_account.execute(["docker", "tag", loaded[0], ref])


def stage(release, output):
    target = deployment_target.load("qa")
    if target["stack"] != "clean-platform":
        raise ValueError("Expected the reviewed clean platform target")
    account = clean_account.Account("qa", target["account_id"])
    if account.aws("sts", "get-caller-identity")["Account"] != account.account:
        raise ValueError("Unexpected QA credentials")
    release = Path(release)
    candidate = clean_account.script("candidate-evidence").verify_archives(release)
    extended = sorted(f"{name}-service" for name in clean_account.INTEGRATION)
    names = (*clean_account.SERVICES, *(extended if set(candidate["images"]) & set(extended) else ()))
    if set(candidate["images"]) != set(names) or not candidate["frontend"]:
        raise ValueError("Live clean QA requires the web and the four core services, or the nine services; partial PROD tests are separate")
    registry = f"{account.account}.dkr.ecr.{account.region}.amazonaws.com"
    frontend_sha = candidate["frontend"]["sha256"]
    web_key = hashlib.sha256(frontend_sha.encode() + b"".join(
        (web_image.SOURCE / name).read_bytes().replace(b"\r\n", b"\n")
        for name in ("Dockerfile", "default.conf.template"))).hexdigest()
    entries = {}
    for name in (*names, "web"):
        artifact = candidate["images"].get(name)
        tag = "release-" + (artifact["archive_sha256"] if artifact else web_key)[:24]
        repository = f"{account.project}/{name}"
        ref = f"{registry}/{repository}:{tag}"
        digest, config = account.pushed(name, tag)
        if digest is None:
            if os.environ.get("STAGE_ONLY") != "true":
                raise ValueError(f"{name} is missing; stage the approved archives before validation")
            if artifact:
                archive = release / "images" / f"{name}.tar"
                tag_candidate_image(archive, name, ref)
            else:
                web_image.build(release, ref)
            clean_account.execute(["docker", "push", "-q", ref])
            digest, config = account.pushed(name, tag)
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest or "") or (
                artifact and config != artifact["image_id"]):
            raise ValueError(f"{name} does not match the approved artifact")
        if name == "web":
            packaged_web_matches(release, f"{registry}/{repository}@{digest}")
        entries[name] = {"name": name, "repository": repository, "tag": tag, "digest": digest,
                         "image_config_digest": config}

    sha, run, attempt = (os.environ[key] for key in ("GITHUB_SHA", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"))
    from datetime import datetime, timezone
    manifest = {"schema": 1, "environment": "qa", "source_ref": "refs/heads/qa", "source_commit": sha,
                "release_id": f"qa-{sha[:12]}-{run}-{attempt}", "validated": False, "validated_at": None,
                "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "deployment_target": target,
                "terraform_inputs_sha256": inputs_hash(tf_inputs(target, os.environ["QA_CLEAN_TFVARS_JSON"])),
                "services": [entries[name] for name in clean_account.SERVICES[:2]],
                "projections": [entries[name] for name in names[2:]],
                "web": {**entries["web"], "bundle_sha256": frontend_sha}}
    Path(output).write_text(json.dumps(manifest), encoding="utf-8")


if __name__ == "__main__":
    if sys.argv[1] == "prepare":
        prepare(*sys.argv[2:])
    elif sys.argv[1] == "bind-production":
        bind_production(*sys.argv[2:])
    elif sys.argv[1] == "active":
        print(active())
    elif sys.argv[1] == "stage":
        stage(*sys.argv[2:])
    else:
        raise SystemExit("Expected prepare or stage")
