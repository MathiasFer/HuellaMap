"""Local-only certificate issuer. Run separately from the S3 broker."""

from datetime import datetime, timezone
import os
from pathlib import Path
import socket
import socketserver
import struct

from cryptography import x509
from cryptography.hazmat.primitives import serialization

from client_certificate import MAX_CSR_BYTES, issue_reports_client_certificate

SOCKET = Path("/run/hm36-storage-issuer/renew.sock")
MAX_CERT_BYTES = 4096


def read_frame(stream, limit):
    size = int.from_bytes(stream.read(2), "big")
    if not 0 < size <= limit:
        raise ValueError("Invalid renewal frame")
    data = stream.read(size)
    if len(data) != size:
        raise ValueError("Incomplete renewal frame")
    return data


def frame(data):
    return len(data).to_bytes(2, "big") + data


class RenewalRequest(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(3)
        credentials = self.connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        _, uid, _ = struct.unpack("3i", credentials)
        if uid != self.server.broker_uid:
            return
        try:
            csr = read_frame(self.rfile, MAX_CSR_BYTES)
            leaf = issue_reports_client_certificate(
                csr, self.server.issuer, self.server.signing_key, datetime.now(timezone.utc)
            )
            self.wfile.write(frame(leaf))
        except (OSError, ValueError, x509.ExtensionNotFound):
            return


def main():
    if os.geteuid() == 0:
        raise SystemExit("The certificate issuer must run without root privileges")
    issuer = x509.load_pem_x509_certificate(Path(os.environ["REPORTS_RENEWAL_CA"]).read_bytes())
    signing_key = serialization.load_pem_private_key(
        Path(os.environ["REPORTS_RENEWAL_CA_KEY"]).read_bytes(), password=None
    )
    SOCKET.unlink(missing_ok=True)
    with socketserver.UnixStreamServer(str(SOCKET), RenewalRequest) as server:
        server.issuer = issuer
        server.signing_key = signing_key
        server.broker_uid = int(os.environ["REPORTS_RENEWAL_BROKER_UID"])
        SOCKET.chmod(0o660)
        server.serve_forever()


if __name__ == "__main__":
    main()
