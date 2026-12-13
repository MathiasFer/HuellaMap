"""Broker-side transport for certificate renewal. No signing material is held here."""

import socket

SOCKET = "/run/hm36-storage-issuer/renew.sock"
MAX_CSR_BYTES = 4096
MAX_CERT_BYTES = 4096


def renew_certificate(csr):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(3)
        connection.connect(SOCKET)
        connection.sendall(len(csr).to_bytes(2, "big") + csr)
        with connection.makefile("rb") as stream:
            size = int.from_bytes(stream.read(2), "big")
            if not 0 < size <= MAX_CERT_BYTES:
                raise ValueError("Renewal failed")
            certificate = stream.read(size)
            if len(certificate) != size:
                raise ValueError("Renewal failed")
            return certificate
