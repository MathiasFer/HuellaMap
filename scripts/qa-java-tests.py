"""Execute and require Maven tests for the explicitly selected QA services."""
import argparse
import json
from pathlib import Path
import subprocess
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
SERVICES = {"reports-service", "search-service", "analytics-service"}


def select(raw):
    selected = json.loads(raw)
    if (not isinstance(selected, list) or not selected
            or any(not isinstance(service, str) or service not in SERVICES for service in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError("Expected a nonempty list of distinct QA Java services")
    return selected


def run(category, selected):
    for service in selected:
        cwd = ROOT / "services" / service
        summary = None
        if category == "unit":
            if not (cwd / "src/test").is_dir() and not (cwd / "Dockerfile").is_file():
                print(f"{service}: incomplete increment without tests; compiling only")
                subprocess.run(["mvn", "-B", "compile"], cwd=cwd, check=True)
                continue
            tests = ("*Test,!*IntegrationTest,!SeaweedPhotoSigningTest,!S3ObjectStorageTest"
                     if service == "reports-service" else "*Test")
            command = [f"-Dtest={tests}", "test"]
        elif service == "reports-service":
            command = ["-Dtest=*IntegrationTest,SeaweedPhotoSigningTest,S3ObjectStorageTest,"
                       "N8nWebhookClientTest,FailedEventRecoveryTest", "test"]
        else:
            command = ["-Dtest=NoUnitTests", "-Dsurefire.failIfNoSpecifiedTests=false",
                       "-Dfailsafe.failIfNoSpecifiedTests=true", "verify"]
            summary = cwd / "target" / "failsafe-reports" / "failsafe-summary.xml"
            summary.unlink(missing_ok=True)
        subprocess.run(["mvn", "-B", *command], cwd=cwd, check=True)
        if summary is not None:
            result = ElementTree.parse(summary).getroot()
            if int(result.findtext("completed", "0")) <= int(result.findtext("skipped", "0")):
                raise ValueError(f"No functional Maven tests executed for {service}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("category", choices=("unit", "functional"))
    parser.add_argument("services")
    args = parser.parse_args()
    try:
        selected = select(args.services)
        # Functional tests need a complete service; a partial increment has the sources but no Dockerfile yet.
        marker = "pom.xml" if args.category == "unit" else "Dockerfile"
        if set(selected) != {service for service in SERVICES if (ROOT / "services" / service / marker).is_file()}:
            raise ValueError("Java tests must cover every Java service present in the tree")
        run(args.category, selected)
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
