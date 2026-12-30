"""Last container of the backup task: sends the archive to the temporary encrypted bucket."""
import os
import urllib.request

try:
    with open("/work/backup.tar", "rb") as stream:
        size = str(os.fstat(stream.fileno()).st_size)
        request = urllib.request.Request(os.environ["UPLOAD"], data=stream, method="PUT", headers={"Content-Length": size})
        with urllib.request.urlopen(request, timeout=300):
            print(f"{size} bytes sent")
except OSError as error:
    # The address is a temporary credential: never print it.
    raise SystemExit(f"Upload failed: {type(error).__name__}") from None
