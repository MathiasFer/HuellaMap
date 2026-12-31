"""Sidecar: gives the AWS SDK of this task the temporary S3 credentials of its service.

The data host issues them, limited to the files of the service, to the owner of the client certificate. The SDKs accept a
credential address in the loopback interface, which only the containers of this task share. Nothing is stored or printed.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import ssl
import sys
import tempfile
import urllib.request


def context():
    tls = ssl.create_default_context(cadata=os.environ["STORAGE_CA"])
    with tempfile.NamedTemporaryFile("w", suffix=".pem") as file:  # the ssl module only reads it from a file
        file.write(os.environ["STORAGE_KEY"] + "\n" + os.environ["STORAGE_CERTIFICATE"])
        file.flush()
        tls.load_cert_chain(file.name)
    return tls


TLS = context()


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def do_GET(self):
        try:
            with urllib.request.urlopen(os.environ["STORAGE_URL"], timeout=5, context=TLS) as response:
                status, body = 200, response.read(20_000)
        except OSError as error:
            print(f"Storage credentials not available: {type(error).__name__}", file=sys.stderr, flush=True)
            status, body = 503, b"{}"
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("127.0.0.1", 9100), Handler).serve_forever()
