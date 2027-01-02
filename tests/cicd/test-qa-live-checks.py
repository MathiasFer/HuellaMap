"""Offline tests of two live QA checks (HM-57): the DNS step before the load test, and the closed reports that Analytics hides."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[2]
HOST = "qa.example.org"


def load_step():
    """The real script of the workflow."""
    text = (ROOT / ".github/workflows/deploy-qa.yml").read_text(encoding="utf-8")
    step = text.split("- name: Load test the public read-only Reports API\n", 1)[1]
    return textwrap.dedent(step.split("run: |\n", 1)[1].split("\n\n      - name:", 1)[0])


class LoadTestNameTest(unittest.TestCase):
    def run_step(self, failures, addresses):
        """getent fails that many times and then answers; docker only writes its arguments."""
        with tempfile.TemporaryDirectory() as folder:
            fakes = textwrap.dedent(f"""
                sleep() {{ :; }}
                getent() {{
                  echo x >> tries
                  (( $(wc -l < tries) > {failures} )) || return 2
                  printf '%s STREAM\\n%s DGRAM\\n' {" ".join(f"{one} {one}" for one in addresses)}
                }}
                docker() {{ printf '%s\\n' "$@" > docker-arguments; }}
                """)
            Path(folder, "step.sh").write_text(fakes + load_step(), encoding="utf-8", newline="\n")
            result = subprocess.run(["bash", "step.sh"], cwd=folder, capture_output=True, text=True, env={
                **os.environ, "QA_BASE_URL": f"https://{HOST}", "RUNNER_TEMP": ".", "GITHUB_WORKSPACE": "."})
            arguments = Path(folder, "docker-arguments")
            return result, arguments.read_text(encoding="utf-8").splitlines() if arguments.exists() else None

    def test_every_address_is_given_to_k6(self):
        result, arguments = self.run_step(0, ["192.0.2.1", "192.0.2.2"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([row for row in arguments if "add-host" in row], [f"--add-host={HOST}:192.0.2.1", f"--add-host={HOST}:192.0.2.2"])
        self.assertNotIn("warning", result.stdout)

    def test_a_dns_failure_is_reported_and_not_measured(self):
        result, arguments = self.run_step(2, ["192.0.2.1"])
        self.assertEqual((result.returncode, result.stdout.count("::warning::")), (0, 2), result.stderr)
        self.assertIn(f"--add-host={HOST}:192.0.2.1", arguments)

    def test_without_an_address_nothing_is_measured(self):
        result, arguments = self.run_step(99, ["192.0.2.1"])
        self.assertEqual((result.returncode, arguments), (1, None))

    def test_the_limits_stay(self):
        script = (ROOT / "tests/load/reports-api.js").read_text(encoding="utf-8")
        for limit in ('http_req_duration: ["p(95)<1000"]', 'http_req_failed: ["rate<0.01"]', 'checks: ["rate>0.99"]'):
            self.assertIn(limit, script)


class ClosedReportsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Only the function: its module needs the settings of a live QA.
        source = (ROOT / "tests/e2e/test_qa_new_services_e2e.py").read_text(encoding="utf-8")
        space = {}
        exec(re.search(r"^def closed_agrees.*?(?=^def )", source, re.S | re.M).group(), space)
        cls.agrees = staticmethod(space["closed_agrees"])

    def status(self, active, expired, unknown, closed):
        return {"active": active, "expiredWithoutClosure": expired, "validityUnknown": unknown, "closed": closed}

    def test_visible_figures_must_be_exact(self):
        privacy = {"minimumGroupSize": 5, "withheldValues": 0}
        self.assertTrue(self.agrees(self.status(20, 5, 0, 13), 38, 13, privacy))
        self.assertFalse(self.agrees(self.status(20, 5, 0, 12), 38, 13, privacy))
        self.assertFalse(self.agrees(self.status(20, 4, 0, 13), 38, 13, privacy))

    def test_hidden_figures_must_fit_and_be_protected(self):
        privacy = {"minimumGroupSize": 5, "withheldValues": 7}
        self.assertTrue(self.agrees(self.status(22, None, 0, None), 38, 13, privacy))      # 3 expired: the small group
        self.assertFalse(self.agrees(self.status(18, None, 0, None), 38, 13, privacy))     # 7 and 13: nothing to hide
        self.assertFalse(self.agrees(self.status(25, None, 0, None), 38, 13, privacy))     # no room for the small group
        self.assertFalse(self.agrees(self.status(25, 0, 0, None), 38, 13, privacy))        # one alone can be calculated
        self.assertFalse(self.agrees(self.status(22, None, 0, None), 38, 13, {"minimumGroupSize": 5, "withheldValues": 0}))


if __name__ == "__main__":
    unittest.main()
