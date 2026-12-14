"""Last container of the database backup task: sends each dump and its checksum to the temporary encrypted bucket."""
import hashlib
import json
import os
from pathlib import Path
import urllib.request

WORK = Path("/work")


def put(url, data, size):
    request = urllib.request.Request(url, data=data, method="PUT", headers={"Content-Length": str(size)})
    with urllib.request.urlopen(request, timeout=300):
        pass


try:
    # {"reports": "<address>", "reports.sha256": "<address>", ...}; each one expires in 15 minutes.
    addresses = json.loads(os.environ["UPLOADS"])
    for name in ("keycloak", "reports", "n8n"):
        dump = WORK / f"{name}.dump"
        with dump.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest().encode()
            stream.seek(0)
            put(addresses[name], stream, dump.stat().st_size)
        put(addresses[f"{name}.sha256"], digest, len(digest))
        print(f"{name}: {dump.stat().st_size} bytes")
except OSError as error:
    # The address is a temporary credential: never print it.
    raise SystemExit(f"Upload failed: {type(error).__name__}") from None
