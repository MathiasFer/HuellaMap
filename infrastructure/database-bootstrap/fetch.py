"""First container of the database bootstrap task: the pinned RDS CA and the optional dumps to restore."""
import hashlib
import json
import os
from pathlib import Path
import urllib.request

WORK = Path("/work")
# [{"name": "reports", "url": "<short-lived address>", "sha256": "..."}]; empty for a new installation.
DUMPS = json.loads(os.environ.get("RESTORE_DUMPS") or "[]")


def fetch(url, target, sha256):
    digest = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as response, target.open("wb") as stream:
        while block := response.read(1 << 20):
            digest.update(block)
            stream.write(block)
    if digest.hexdigest() != sha256:
        raise SystemExit(f"Unexpected checksum: {target.name}")
    target.chmod(0o644)


try:
    fetch(os.environ["RDS_CA_URL"], WORK / "rds.pem", os.environ["RDS_CA_SHA256"])
    for dump in DUMPS:
        if dump["name"] not in {"keycloak", "reports", "n8n", "map", "organizations", "scraper"}:
            raise SystemExit("Search and Analytics are not restored; they are rebuilt from Reports")
        fetch(dump["url"], WORK / f"{dump['name']}.dump", dump["sha256"])
except OSError as error:
    # The address is a temporary credential: never print it.
    raise SystemExit(f"Download failed: {type(error).__name__}") from None
