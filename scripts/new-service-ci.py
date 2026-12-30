"""Run the selected new-service suites using only local test dependencies."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from xml.etree import ElementTree

PYTHON_SETUP = {
    "scraper-service": ("SCRAPER_INTEGRATION", ("database", "storage", "test-broker", "test-telemetry")),
    "enrichment-service": ("ENRICHMENT_INTEGRATION", ("database", "broker", "storage")),
    "deduplication-service": ("DEDUPLICATION_INTEGRATION", ("database", "pooler", "broker", "kafka")),
}
JAVA = {"map-service", "organization-service"}
ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = {
    "external-scraper": ("scraper-service", (
        "test_fifty_posts_are_stored_once_and_give_one_event_each",
        "test_the_state_and_the_event_change_together",
        "test_an_event_that_no_queue_receives_is_not_marked",
    )),
    "enrichment-recovery": ("enrichment-service", (
        "test_a_failure_waits_returns_and_ends_well",
        "test_after_the_last_attempt_the_reason_goes_to_the_dead_letter_queue",
        "test_a_worker_that_dies_before_the_confirmation_repeats_without_a_second_effect",
    )),
    "deduplication-delivery": ("deduplication-service", (
        "test_from_queue_to_queue",
        "test_a_failed_message_keeps_its_identity",
        "test_the_first_index_and_the_changes_come_from_kafka",
    )),
    "reports-lifecycle": ("reports-service", (
        "ReportsServiceIntegrationTest#publishesActualReportsEventsToSearchAndAnalytics",
    )),
    "geographic-projection": ("map-service", (
        "duplicatesAndOlderVersionsChangeNothingAndMovesAreFollowed",
        "closedAndWithdrawnReportsKeepOnlyTheirIdAndVersion",
        "aBrokenEventIsQuarantinedWithoutItsContentAndDoesNotStopTheNextOne",
    )),
}



def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def maven(cwd, *args):
    wrapper = cwd / ("mvnw.cmd" if os.name == "nt" else "mvnw")
    run(str(wrapper) if wrapper.is_file() else "mvn", "-B", *args, cwd=cwd)


def require_results(path):
    report = ElementTree.parse(path)
    suites = report.findall(".//testsuite") if report.getroot().tag != "testsuite" else [report.getroot()]
    if not any(int(suite.get("tests", 0)) > int(suite.get("skipped", 0)) for suite in suites):
        raise ValueError(f"No executed tests in {path.name}")


def python_service(service, cwd, category, cases=()):
    flag, dependencies = PYTHON_SETUP[service]
    with tempfile.TemporaryDirectory() as folder:
        report = str(Path(folder) / "results.xml")
        environment = {**os.environ, flag: "1" if category == "functional" else "0", "AWS_EC2_METADATA_DISABLED": "true"}
        compose = ("docker", "compose", "-p", f"hm58-{service}-{os.getpid()}")
        if service == "scraper-service":
            compose += ("--profile", "test")
        if category == "unit":
            run(sys.executable, "-m", "pip", "install", ".[test]", cwd=cwd)
            if service == "scraper-service":
                browser_options = ("--with-deps",) if os.environ.get("GITHUB_ACTIONS") == "true" else ()
                run(sys.executable, "-m", "playwright", "install", *browser_options, "chromium", cwd=cwd)
            run(sys.executable, "-m", "pytest", "--ignore=tests/test_integration.py", "--junitxml", report,
                cwd=cwd, env=environment)
        else:
            try:
                run(*compose, "up", "-d", "--wait", *dependencies, cwd=cwd)
                targets = [f"tests/test_integration.py::{test}" for test in cases] or ["tests/test_integration.py"]
                run(sys.executable, "-m", "pytest", *targets, "--junitxml", report,
                    cwd=cwd, env=environment)
            finally:
                subprocess.run((*compose, "down", "--volumes"), cwd=cwd, check=False)
        require_results(report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("category", choices=("unit", "functional"))
    parser.add_argument("service", choices=sorted(PYTHON_SETUP.keys() | JAVA | {"reports-service"}))
    parser.add_argument("--scenario", choices=SCENARIOS, help="Select existing cases for a local functional rehearsal.")
    args = parser.parse_args()
    cwd = ROOT / "services" / args.service
    cases = ()
    if args.scenario:
        service, cases = SCENARIOS[args.scenario]
        if args.category != "functional" or service != args.service:
            parser.error("The scenario requires its matching service and the functional category")
        if not (cwd / "Dockerfile").is_file():
            parser.error(f"{service} is pending in this worktree")
    if args.service == "reports-service":
        if args.scenario != "reports-lifecycle":
            parser.error("Reports is supported here only through the local lifecycle rehearsal")
        for projection in ("search-service", "analytics-service"):
            maven(ROOT / "services" / projection, "-DskipTests", "package")
        report = cwd / "target/surefire-reports/TEST-org.huellamap.reports.ReportsServiceIntegrationTest.xml"
        report.unlink(missing_ok=True)
        maven(cwd, f"-Dtest={cases[0]}", "-Dhm41.e2e=true", "test")
        require_results(report)
    elif args.service in PYTHON_SETUP:
        python_service(args.service, cwd, args.category, cases)
    elif args.category == "unit":
        maven(cwd, "-Dtest=*Test", "-Dsurefire.failIfNoSpecifiedTests=true", "test")
    else:
        report = cwd / "target/failsafe-reports/failsafe-summary.xml"
        report.unlink(missing_ok=True)
        selected = "MapServiceIT#" + "+".join(cases) if cases else "*IT"
        maven(cwd, "-Dtest=NoUnitTests", "-Dsurefire.failIfNoSpecifiedTests=false",
              f"-Dit.test={selected}", "-Dfailsafe.failIfNoSpecifiedTests=true", "verify")
        summary = ElementTree.parse(report).getroot()
        if int(summary.findtext("completed", "0")) <= int(summary.findtext("skipped", "0")):
            raise ValueError("No functional tests executed")


if __name__ == "__main__":
    main()
