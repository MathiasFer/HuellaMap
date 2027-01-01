"""Run the monitoring Compose smoke against fixed local fixtures and remove it afterwards."""
import base64
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from mqtt_metrics import metrics

ROOT = Path(__file__).resolve().parent
BACKEND = ("reports", "search", "analytics", "map", "organization")
ALL = ("identity", *BACKEND, "scraper", "deduplication", "enrichment")
FIXTURE_IMAGE = "nginx:1.27.3-alpine@sha256:814a8e88df978ade80e584cc5b333144b9372a8e3c98872d07137dbf3b44d0e4"


def cmd(*args, env=None, check=True):
    return subprocess.run(args, cwd=ROOT, env=env, check=check, text=True, capture_output=True)


def test(directory):
    password = secrets.token_urlsafe()
    secret = directory / "admin"
    secret.write_text(password, encoding="ascii")
    token, client = secrets.token_urlsafe(), secrets.token_urlsafe()
    client_file = directory / "client"
    client_file.write_text(client, encoding="ascii")
    mqtt = directory / "mqtt"
    mqtt.mkdir()
    values = metrics({"type": "PROGRESS", "postsFound": 8, "postsStored": 4, "failures": 1,
                      "runId": "synthetic-identifier-must-not-appear"}, 100, 110, 120)
    assert "synthetic-identifier-must-not-appear" not in values
    (mqtt / "metrics").write_bytes(values.encode("ascii"))

    nonce = secrets.token_hex(4)
    project = "hm-observe-test-" + nonce
    probe_fixture = project + "-fixture"
    network = project + "-targets"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {**os.environ, "OBS_CLIENT_SECRET_FILE": str(client_file), "OBS_GRAFANA_PASSWORD_FILE": str(secret),
           "OBS_GRAFANA_PORT": str(port), "OBS_TARGET_NETWORK": network,
           "OBS_MQTT_METRICS_DIR": str(mqtt), "OBS_QUERY_PREFIX": "172.30." + str(100+secrets.randbelow(100))}
    compose = ("docker", "compose", "-p", project, "--profile", "mqtt")
    origin = f"http://127.0.0.1:{port}"
    auth = "Basic " + base64.b64encode(("admin:" + password).encode()).decode()

    def get(path, authenticated=True):
        headers = {"Authorization": auth} if authenticated else {}
        with urlopen(Request(origin + path, headers=headers), timeout=5) as response:
            return json.load(response)

    def query(expr):
        return get("/api/datasources/proxy/uid/huellamap-prometheus/api/v1/query?" + urlencode({"query": expr}))["data"]["result"]

    fixture = directory / "default.conf"
    fixture.write_text(r'''
server {
  listen 8080;
  listen 9000;
  default_type text/plain;
  location ~ ^/(health/ready|auth/health/ready|actuator/health/readiness)$ { return 200 "ready"; }
  location = /auth/metrics { return 200 "process_cpu_usage 0.01\n"; }
  location = /auth/realms/huellamap/protocol/openid-connect/token {
    default_type application/json;
    if ($http_authorization != "Basic CLIENT_PLACEHOLDER") { return 401; }
    return 200 '{"access_token":"TOKEN_PLACEHOLDER","token_type":"Bearer","expires_in":15}';
  }
  location = /actuator/prometheus {
    if ($http_authorization != "Bearer TOKEN_PLACEHOLDER") { return 401; }
    return 200 'http_server_requests_seconds_count{uri="/api/reports/mine",status="200"} 10\nhttp_server_requests_seconds_count{uri="/api/reports/private-person",status="200"} 5\nreports_outbox_pending 2\n';
  }
}
'''.replace("TOKEN_PLACEHOLDER", token).replace(
        "CLIENT_PLACEHOLDER", base64.b64encode(f"observability:{client}".encode()).decode()).strip(), encoding="ascii")
    try:
        cmd(*compose, "config", "--quiet", env=env)
        cmd(*compose, "up", "-d", "--pull", "never", env=env)
        mount = f"type=bind,source={fixture},target=/etc/nginx/conf.d/default.conf,readonly"
        aliases = [item for service in ALL for item in ("--network-alias", service+"-service")]
        cmd("docker", "run", "-d", "--pull=never", "--name", probe_fixture, "--network", network,
            *aliases, "--mount", mount, FIXTURE_IMAGE)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            try:
                probes = query('probe_success{job="health"} == 1')
                private = query('http_server_requests_seconds_count{uri="/api/reports/private-person"}')
                api = query('http_server_requests_seconds_count{service="reports",uri="/api/reports/mine"}')
                mqtt_samples = query("scraper_mqtt_posts_stored")
                dashboards = get("/api/search?type=dash-db")
                if len(probes) == 9 and api and mqtt_samples and len(dashboards) == 3:
                    assert not private
                    # The five services, with the token that Prometheus requested by itself.
                    assert {item["metric"]["service"] for item in query("reports_outbox_pending")} == set(BACKEND)
                    assert {item["metric"]["service"] for item in probes} == set(ALL)
                    break
            except (OSError, KeyError, ValueError):
                pass
            time.sleep(3)
        else:
            raise AssertionError("Nine healthy probes, API histogram family, three dashboards or MQTT metric did not arrive")
        try:
            get("/api/search?type=dash-db", authenticated=False)
            raise AssertionError("Grafana exposed dashboard metadata anonymously")
        except HTTPError as error:
            assert error.code == 401
        for service in ("blackbox", "prometheus", "mqtt-metrics"):
            identifier = cmd(*compose, "ps", "-q", service, env=env).stdout.strip()
            assert identifier and not cmd("docker", "port", identifier).stdout.strip()
        ids = cmd(*compose, "ps", "-q", env=env).stdout.split()
        print(cmd("docker", "stats", "--no-stream", "--format", "{{.Name}} {{.MemUsage}}", *ids).stdout.strip())
        print("Passed: nine service aliases, authenticated scrape, route privacy, MQTT bridge, three dashboards, private ports.")
    finally:
        cmd("docker", "rm", "-f", probe_fixture, check=False)
        cmd(*compose, "down", "--volumes", env=env, check=False)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="huellamap-observability-") as directory:
        try:
            test(Path(directory))
        except subprocess.CalledProcessError as error:
            raise SystemExit(error.stderr.strip() or f"Command exited with status {error.returncode}") from None
