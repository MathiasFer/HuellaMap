"""Build candidate archives or reuse an explicitly approved, content-matched archive."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

SERVICES = ("identity-service", "reports-service", "search-service", "analytics-service")
EXTENDED = ("scraper-service", "enrichment-service", "deduplication-service", "map-service", "organization-service")
PYTHON = {"scraper-service", "enrichment-service", "deduplication-service"}
FROM = re.compile(r"^FROM (\S+)(.*)$", re.MULTILINE)
SHA = re.compile(r"sha256:[a-f0-9]{64}")


def git(*args):
    return subprocess.check_output(["git", *args])


def fingerprint(context, dockerfile, arguments):
    root = context.as_posix()
    paths = ("Dockerfile", ".dockerignore", "realm/huellamap-realm.json") if context.name == "identity-service" else (
        "Dockerfile", ".dockerignore", "pom.xml", "src")
    if context.name in PYTHON:
        paths = ("Dockerfile", ".dockerignore", "pyproject.toml", "src")
    tracked = git("ls-tree", "-r", "-z", "HEAD", "--", *(f"{root}/{path}" for path in paths))
    paths = ["contracts/events/reports/v1", "contracts/events/reports/v2"]
    if context.name == "reports-service":
        paths.append("contracts/events/reports/webhook")
    # New image contexts do not COPY shared contract directories. Vendored schemas are under src.
    contracts = git("ls-tree", "-r", "-z", "HEAD", "--", *paths) if context.name in SERVICES[1:] else b""
    return hashlib.sha256(b"\0".join((b"linux/amd64:v1", tracked, contracts,
                                     dockerfile.encode(), json.dumps(arguments, sort_keys=True).encode()))).hexdigest()


def pin(match):
    base, suffix = match.groups()
    if "@" in base:
        if not SHA.fullmatch(base.rsplit("@", 1)[1]):
            raise ValueError("Invalid base image digest")
        return match.group()
    result = subprocess.check_output(["docker", "buildx", "imagetools", "inspect", base], text=True)
    digest = re.search(r"^Digest:\s+(sha256:[a-f0-9]{64})$", result, re.MULTILINE)
    if not digest:
        raise ValueError(f"Cannot resolve base image {base}")
    return f"FROM {base}@{digest[1]}{suffix}"


def main():
    out = Path(sys.argv[1])
    approved = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    entries = {}
    if approved:
        raw = (approved / "candidate.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != os.environ["APPROVED_CANDIDATE_SHA256"]:
            raise ValueError("Prior candidate does not match the explicitly approved checksum")
        entries = json.loads(raw)["images"]
    (out / "images").mkdir(parents=True, exist_ok=True)
    fingerprints = {}
    ca = os.environ.get("PROJECTION_RDS_CA_SHA256", "")
    extension = json.loads(os.environ.get("CANDIDATE_EXTENSIONS", "[]"))
    if (not isinstance(extension, list) or any(name not in EXTENDED for name in extension)
            or len(set(extension)) != len(extension)):
        raise ValueError("Invalid candidate extension scope")
    for service in (*SERVICES, *extension):
        context = Path("services") / service
        if not (context / "Dockerfile").is_file():
            if service in extension:
                raise ValueError(f"Selected extension is not in the candidate tree: {service}")
            continue
        dockerfile = (context / "Dockerfile").read_text(encoding="utf-8")
        dockerfile = FROM.sub(pin, dockerfile)
        args = {}
        if service in {"search-service", "analytics-service", "map-service", "organization-service"}:
            if not re.fullmatch(r"[a-f0-9]{64}", ca):
                raise ValueError("Missing projection RDS CA fingerprint")
            args["RDS_CA_SHA256"] = ca
        key = fingerprint(context, dockerfile, args)
        fingerprints[service] = key
        archive = out / "images" / f"{service}.tar"
        prior = entries.get(service, {})
        if prior.get("build_inputs_sha256") == key:
            source = approved / "images" / archive.name
            with source.open("rb") as stream:
                actual = hashlib.file_digest(stream, "sha256").hexdigest()
            if actual != prior["archive_sha256"]:
                raise ValueError(f"Approved archive integrity failure: {service}")
            shutil.copyfile(source, archive)
            print(f"{service}: reused approved image")
            continue
        if os.environ.get("REUSE_ONLY") == "true":
            raise ValueError(f"No approved matching build inputs for {service}; a validation-only run cannot rebuild it")
        tag = f"huellamap-candidate/{service}:{os.environ['GITHUB_SHA']}"
        command = ["docker", "build", "--platform", "linux/amd64", "-f", "-", "-t", tag]
        for name, value in args.items():
            command.extend(["--build-arg", f"{name}={value}"])
        subprocess.run([*command, str(context)], input=dockerfile.encode(), check=True)
        subprocess.run(["docker", "save", "-o", str(archive), tag], check=True)
    (out / "build-inputs.json").write_text(json.dumps(fingerprints), encoding="utf-8")


if __name__ == "__main__":
    main()
