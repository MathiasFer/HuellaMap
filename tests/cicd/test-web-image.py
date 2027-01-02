"""Builds the web image from a small release and checks its routes against a simulated HTTPS API."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import web_image  # noqa: E402

NAME = "hm-web-image-test"
PROXY = "nginx:1.27.3-alpine@sha256:814a8e88df978ade80e584cc5b333144b9372a8e3c98872d07137dbf3b44d0e4"
API = """server { listen 443 ssl; server_name api.test; client_max_body_size 0;
ssl_certificate /tls/api.pem; ssl_certificate_key /tls/api.key;
location / { default_type text/plain; return 200 "$host|$request_uri|$http_authorization|$http_cookie"; } }"""


def docker(*args, check=True):
    return subprocess.run(["docker", *args], check=check, capture_output=True, text=True).stdout.strip()


# The public load balancer sends these paths to Reports, before the web container.
LOAD_BALANCER = {"reports", "geocoding"}


class WebImageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        release = Path(cls.folder.name)
        with tarfile.open(release / "frontend.tgz", "w:gz") as archive:
            for name, content in {"index.html": b"<web>", "assets/app.js": b"code"}.items():
                entry = tarfile.TarInfo(name)
                entry.size, entry.mode = len(content), 0o600
                archive.addfile(entry, io.BytesIO(content))
        digest = hashlib.sha256((release / "frontend.tgz").read_bytes()).hexdigest()
        (release / "candidate.json").write_text(json.dumps({"frontend": {"sha256": digest}}))
        web_image.build(release, NAME)
        cls.release = release
        cls.tearDownClass(folder=False)
        docker("network", "create", NAME)
        docker("run", "-d", "--name", NAME + "-api", "--network", NAME, "--network-alias", "api.test", "--entrypoint", "sh", PROXY,
               "-c", "apk add -q openssl && mkdir /tls && openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=api.test "
               "-addext subjectAltName=DNS:api.test -keyout /tls/api.key -out /tls/api.pem 2>/dev/null && "
               f"printf '%s' '{API}' > /etc/nginx/conf.d/default.conf && exec nginx -g 'daemon off;'")
        certificate = cls.wait(lambda: docker("exec", NAME + "-api", "cat", "/tls/api.pem", check=False))
        docker("run", "-d", "--name", NAME, "--network", NAME, "-e", "API_URL=https://api.test/stage", "-e", "CA=" + certificate,
               # Only the test changes the name server and adds the simulated certificate authority.
               "--entrypoint", "sh", NAME, "-c", "echo \"$CA\" >> /etc/ssl/certs/ca-certificates.crt; "
               "sed -i 's/169.254.169.253/127.0.0.11/' /etc/nginx/templates/default.conf.template; "
               "exec /docker-entrypoint.sh nginx -g 'daemon off;'")
        cls.wait(lambda: cls.get("/health") == ("200", "ok") and cls.get("/api/search/x")[0] == "200")

    @classmethod
    def tearDownClass(cls, folder=True):
        docker("rm", "-f", NAME, NAME + "-api", check=False)
        docker("network", "rm", NAME, check=False)
        if folder:
            docker("rmi", "-f", NAME, check=False)
            cls.folder.cleanup()

    @staticmethod
    def wait(condition):
        import time
        for _ in range(60):
            if result := condition():
                return result
            time.sleep(1)
        raise AssertionError("The test containers did not start: " + docker("logs", NAME, check=False))

    @staticmethod
    def get(path, *headers):
        output = docker("exec", NAME, "curl", "-s", "-w", "\n%{http_code}", *headers, "http://127.0.0.1:8080" + path, check=False)
        body, _, status = output.rpartition("\n")
        return status, body

    def test_pages(self):
        self.assertEqual(self.get("/"), ("200", "<web>"))
        self.assertEqual(self.get("/reports/123"), ("200", "<web>"))
        self.assertEqual(self.get("/assets/app.js"), ("200", "code"))
        self.assertEqual(self.get("/assets/missing.js")[0], "404")

    def test_search_and_analytics_go_to_the_api_with_the_token_and_without_cookies(self):
        status, body = self.get("/api/analytics/reports/summary?a=b%20c", "-H", "Authorization: Bearer t", "-H", "Cookie: session=1")
        self.assertEqual((status, body), ("200", "api.test|/stage/api/analytics/reports/summary?a=b%20c|Bearer t|"))

    def test_map_and_organizations_go_to_the_api(self):
        for path in ("/api/map/density?zoom=5", "/api/organizations", "/api/organizations/mine"):
            self.assertEqual(self.get(path), ("200", f"api.test|/stage{path}||"), path)

    def test_every_service_that_the_web_uses_has_a_route(self):
        """The candidate stack has its own gateway, so only this test sees a path that the web container does not forward."""
        self.assertEqual(self.get("/api/scraper/status"), ("200", "api.test|/stage/api/scraper/status||"))
        source = "".join(file.read_text(encoding="utf-8") for file in (ROOT / "frontend/src").rglob("*.ts*")
                         if ".test." not in file.name)
        used = set(re.findall(r"""['"`]/api/([a-z-]+)""", source))
        self.assertLessEqual({"reports", "search", "analytics", "map", "organizations", "scraper"}, used)
        for service in sorted(used - LOAD_BALANCER):
            self.assertEqual(self.get(f"/api/{service}/x")[0], "200", service)

    def test_every_route_of_the_http_api_passes(self):
        """QA answered 404 for Enrichment and Deduplication: the HTTP API had the routes, and this container did not forward them."""
        spec = importlib.util.spec_from_file_location("coverage", ROOT / "tests/api-smoke/check-gateway-coverage.py")
        coverage = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(coverage)
        paths = {re.sub(r"\{\w+\}", "1", route.split(" ", 1)[1]) for route in coverage.routes()}
        paths = {path for path in paths if path.split("/")[2] not in LOAD_BALANCER}
        self.assertLessEqual({"/api/enrichment/posts/1", "/api/deduplication/assessments", "/api/scraper/status"}, paths)
        for path in sorted(paths):
            self.assertEqual(self.get(path, "-H", "Authorization: Bearer t", "-H", "Cookie: session=1"),
                             ("200", f"api.test|/stage{path}|Bearer t|"), path)

    def test_a_batch_is_accepted_and_a_larger_body_is_not(self):
        for size, expected in ((2_500_000, "200"), (3_500_000, "413")):
            status = docker("exec", NAME, "sh", "-c", f"head -c {size} /dev/zero | curl -s -o /dev/null -w '%{{http_code}}' "
                            "-X PUT --data-binary @- http://127.0.0.1:8080/api/organizations/1/batches/2", check=False)
            self.assertEqual(status, expected)

    def test_other_services_never_return_the_web_page(self):
        for path in ("/api/reports", "/api/unknown", "/api/organizationsx", "/auth/realms", "/api/enrichment", "/api/enrichment/",
                     "/api/enrichment/postsx", "/api/enrichment/internal", "/api/enrichment/posts/../internal", "/api/enrichment/health",
                     "/api/deduplication/", "/api/deduplication/assessmentsx", "/api/deduplication/actuator/health",
                     "/api/reports/organization-reports"):
            self.assertEqual(self.get(path, "--path-as-is")[0], "404", path)

    def test_a_changed_bundle_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "candidate.json").write_text(json.dumps({"frontend": {"sha256": "0" * 64}}))
            Path(folder, "frontend.tgz").write_bytes(b"changed")
            with self.assertRaises(SystemExit):
                web_image.build(folder, NAME + "-refused")


if __name__ == "__main__":
    unittest.main()
