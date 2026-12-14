#!/usr/bin/env python3
"""Build the web image from a release directory (candidate.json and frontend.tgz).

Nothing is compiled: the image holds exactly the web bundle that was tested, and the release evidence does not change.

  python3 scripts/web_image.py <release directory> <image tag>
"""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

SOURCE = Path(__file__).resolve().parents[1] / "infrastructure/web"


def build(release, tag):
    bundle = Path(release) / "frontend.tgz"
    expected = json.loads((Path(release) / "candidate.json").read_text(encoding="utf-8"))["frontend"]["sha256"]
    if hashlib.sha256(bundle.read_bytes()).hexdigest() != expected:
        raise SystemExit("The web bundle does not match candidate.json")
    with tempfile.TemporaryDirectory() as folder:
        context = Path(folder)
        with tarfile.open(bundle) as archive:
            archive.extractall(context / "www", filter="data")
        if not (context / "www/index.html").is_file():
            raise SystemExit("The web bundle has no index.html")
        for name in ("Dockerfile", "default.conf.template"):
            shutil.copyfile(SOURCE / name, context / name)
        subprocess.run(["docker", "build", "-q", "--platform", "linux/amd64", "--provenance=false", "-t", tag, folder],
                       check=True)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    build(*sys.argv[1:])
