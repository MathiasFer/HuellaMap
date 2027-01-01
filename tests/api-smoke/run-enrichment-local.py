
"""Run Newman against the real local Enrichment API and disposable MongoDB."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4
from urllib.parse import quote

import jwt
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa

ROOT = Path(__file__).resolve().parents[2]
SERVICE = ROOT / "services/enrichment-service"


def local_socket():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    return sock


def main():
    project = f"hm64-enrichment-{os.getpid()}"
    compose = ("docker", "compose", "-p", project, "-f", str(SERVICE / "compose.yaml"))
    with local_socket() as port:
        mongo = port.getsockname()[1]
    environment = {**os.environ, "ENRICHMENT_DATABASE_PORT": str(mongo)}
    configuration = json.loads(subprocess.check_output((*compose, "config", "--format", "json"), env=environment))
    database = configuration["services"]["database"]["environment"]
    username = quote(database["MONGO_INITDB_ROOT_USERNAME"], safe="")
    password = quote(database["MONGO_INITDB_ROOT_PASSWORD"], safe="")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    public["kid"] = "local-hm64"
    document = json.dumps({"keys": [public]}).encode()

    class Keys(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/jwks":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(document)))
            self.end_headers()
            self.wfile.write(document)

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Keys) as keys, local_socket() as listener:
        issuer = f"http://127.0.0.1:{keys.server_port}"
        os.environ.update({
            "OIDC_ISSUER_URI": issuer, "OIDC_JWKS_URI": issuer + "/jwks",
            "OIDC_AUDIENCE": "enrichment-service",
            "MONGODB_URL": f"mongodb://{username}:{password}@127.0.0.1:{mongo}/enrichment?authSource=admin",
            "MONGODB_DATABASE": "hm64",
            "AWS_EC2_METADATA_DISABLED": "true",
        })
        sys.path.insert(0, str(SERVICE / "src"))
        from enrichment.api import app

        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning"))
        http = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        jwks = threading.Thread(target=keys.serve_forever, daemon=True)
        try:
            subprocess.run((*compose, "up", "-d", "--wait", "--wait-timeout", "90", "database"),
                           check=True, env=environment)
            jwks.start()
            base = f"http://127.0.0.1:{listener.getsockname()[1]}"
            http.start()
            deadline = time.monotonic() + 10
            while not server.started and http.is_alive() and time.monotonic() < deadline:
                time.sleep(0.05)
            if not server.started:
                raise RuntimeError("Local Enrichment failed to start")
            tokens = {
                role: jwt.encode({"sub": str(uuid4()), "iss": issuer, "aud": "enrichment-service",
                                  "exp": int(time.time()) + 180, "realm_access": {"roles": [role]}},
                                 key, algorithm="RS256", headers={"kid": public["kid"]})
                for role in ("ADMIN", "USER")
            }
            runtime = {**os.environ, "ENRICHMENT_BASE": base, "ENRICHMENT_ADMIN_TOKEN": tokens["ADMIN"],
                       "ENRICHMENT_USER_TOKEN": tokens["USER"]}
            subprocess.run(("node", str(Path(__file__).with_name("run.cjs")), "Enrichment health", "Enrichment public",
                            "Enrichment admin", "Enrichment user denial"), env=runtime, check=True)
        finally:
            server.should_exit = True
            if http.is_alive():
                http.join(timeout=10)
            if jwks.is_alive():
                keys.shutdown()
            subprocess.run((*compose, "down", "--volumes"), env=environment, check=True)


if __name__ == "__main__":
    main()
