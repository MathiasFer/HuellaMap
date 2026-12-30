"""Classify repository changes using deterministic service and shared-input rules."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

CORE_SERVICES = {"identity-service", "reports-service", "search-service", "analytics-service"}
PYTHON_SERVICES = {"scraper-service", "enrichment-service", "deduplication-service"}
NEW_SERVICES = PYTHON_SERVICES | {"map-service", "organization-service"}
SERVICES = CORE_SERVICES | NEW_SERVICES
EVENT_DEPENDENTS = {
    "reports": {"reports-service", "search-service", "analytics-service", "map-service", "deduplication-service"},
    "scraper": {"scraper-service", "enrichment-service"},
    "scraper-telemetry": {"scraper-service"},
    "enrichment": {"enrichment-service", "deduplication-service"},
    "deduplication": {"deduplication-service", "reports-service"},
    "organization": {"organization-service"},
}
PROJECTIONS = {"reports-service", "search-service", "analytics-service", "n8n"}
RUNTIME = CORE_SERVICES | {"frontend"}


NATIVE_PACKAGES = {"android", "desktop"}
NATIVE_WORKFLOW = ".github/workflows/native-packages.yml"
FRONTEND_TEST_SUFFIXES = (".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx")


def native_affected(paths):
    selected = set()
    for path in paths:
        if path.lower().endswith(".md"):
            continue
        if path in {"apps/build-web.mjs", NATIVE_WORKFLOW, "scripts/affected-components.py"} or (
            path.startswith("frontend/") and not path.endswith(FRONTEND_TEST_SUFFIXES)
        ):
            selected.update(NATIVE_PACKAGES)
        if path.startswith("apps/android/") or path == "tests/native/android_smoke.py":
            selected.add("android")
        if path.startswith("apps/desktop/") or path == "tests/native/windows_smoke.py":
            selected.add("desktop")
    return selected


FOUNDATION_POLICY_FILES = {
    ".github/workflows/prod-foundation.yml",
    "tests/terraform-foundation/networking.tftest.hcl",
    "tests/terraform-foundation/security.tftest.hcl",
}


def affected(paths):
    paths = set(paths)
    if paths & FOUNDATION_POLICY_FILES and paths <= FOUNDATION_POLICY_FILES | {"scripts/affected-components.py"}:
        return {"terraform-foundation"}
    result = set()
    for path in paths:
        parts = path.split("/")
        if path in FOUNDATION_POLICY_FILES:
            result.add("terraform-foundation")
            continue
        if path.startswith("docs/") or path.lower().endswith(".md"):
            continue
        if path.startswith(("apps/android/", "apps/desktop/")) or path in {
            "apps/build-web.mjs", "tests/native/android_smoke.py", "tests/native/windows_smoke.py",
            NATIVE_WORKFLOW, ".gitignore", ".gitattributes", ".gitleaksignore",
        }:
            continue
        if len(parts) > 2 and parts[0] == "services" and parts[1] in SERVICES:
            result.add(parts[1])
            if parts[1] == "identity-service":
                result.update({"reports-service", "search-service", "analytics-service"})
        elif path.startswith("frontend/"):
            result.add("frontend")
        elif path.startswith("automation/n8n/"):
            result.update({"n8n", "reports-service"})
        elif path.startswith("contracts/events/"):
            result.add("contracts")
            family = parts[2]
            if path.startswith("contracts/events/reports/webhook/"):
                result.update({"reports-service", "n8n"})
            elif path.startswith("contracts/events/reports/v1/"):
                result.update({"reports-service", "search-service", "analytics-service"})
            else:
                result.update(EVENT_DEPENDENTS.get(family, set()))
        elif path.startswith("contracts/openapi/"):
            result.update(SERVICES | {"frontend", "contracts"})
        elif path.startswith("infrastructure/terraform/"):
            result.add("terraform")
        elif path.startswith("tests/identity/"):
            result.update({"identity-service", "reports-service", "tooling"})
        elif path.startswith((
            "scripts/", "tests/", ".github/", "infrastructure/storage-broker/", "infrastructure/database-bootstrap/",
        )) or path in {
            "compose.yaml", "nx.json", "package.json", "package-lock.json", ".env.example",
        }:
            result.update(RUNTIME | {"n8n", "contracts", "tooling"})
            if path in {"scripts/affected-components.py", "scripts/new-service-ci.py", ".github/workflows/ci.yml"}:
                result.update(NEW_SERVICES)
            if path.startswith(".github/workflows/terraform"):
                result.add("terraform")
        else:
            result.update({"tooling", "unclassified"})
    return result


def deliverable(paths):
    result = set()
    for path in paths:
        parts = path.split("/")
        if path.lower().endswith(".md"):
            continue
        if len(parts) > 2 and parts[0] == "services" and parts[1] in SERVICES:
            root = f"services/{parts[1]}/"
            if not path.startswith((root + "src/test/", root + "tests/", root + "dev/", root + "compose.yaml")):
                result.add(parts[1])
        elif path.startswith("frontend/"):
            if not path.endswith(FRONTEND_TEST_SUFFIXES):
                result.add("frontend")
        elif path.startswith("automation/n8n/") and "/test/" not in path:
            result.add("n8n")
    return result


def change_kinds(paths):
    kinds = set()
    for path in paths:
        if path.startswith("docs/") or path.lower().endswith(".md"):
            kinds.add("documentation")
        elif path.startswith(("infrastructure/", "compose.yaml")):
            kinds.add("infrastructure")
        elif deliverable([path]) or path.startswith(("contracts/", "apps/")):
            kinds.add("application")
        else:
            kinds.add("ci")
    return kinds


def testable(selected, root):
    """Components whose checks can run in the incomplete tree of a release/prod-* increment."""
    suites = root / "tests/cicd/run-tests.sh"
    required = {service: [f"services/{service}/Dockerfile"] for service in SERVICES} | {
        "frontend": ["frontend/package.json"],
        "contracts": ["contracts/events/reports/validate.py"],
        "n8n": ["automation/n8n/validate-workflow.mjs", "tests/cicd/test-n8n-deploy.sh"],
        # The delivery suites test each other's scripts, so they run once all of them are present.
        "tooling": ["tests/cicd/run-tests.sh", "tests/cicd/test-hm37-delivery.py", "tests/cicd/test-qa-build-reuse.py",
                    "tests/cicd/test-release-increment.py", "tests/cicd/test-credentials.ps1",
                    *(f"tests/cicd/{name}" for name in (re.findall(r"SCRIPT_DIR/(test-[\w.-]+)", suites.read_text(encoding="utf-8"))
                                                        if suites.is_file() else ()))],
    }
    return {name for name in selected if all((root / path).is_file() for path in required.get(name, ()))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("head")
    parser.add_argument("--qa", action="store_true", help="Use the exact deployed base instead of the merge base.")
    parser.add_argument("--increment", action="store_true", help="Drop components whose checks are not in the tree yet.")
    args = parser.parse_args()
    comparison = [args.base, args.head] if args.qa else [f"{args.base}...{args.head}"]
    names = subprocess.check_output(["git", "diff", "--no-renames", "--name-only", "-z", *comparison, "--"])
    paths = names.decode().strip("\0").split("\0") if names else []
    selected = affected(paths)
    if args.increment:
        complete, selected = selected, testable(selected, Path.cwd())
        print("Not in this increment yet: " + (", ".join(sorted(complete - selected)) or "nothing"), file=sys.stderr)
    services = sorted(name for name in selected & SERVICES if (Path("services") / name / "Dockerfile").is_file())
    print("components=" + json.dumps(sorted(selected), separators=(",", ":")))
    print("services=" + json.dumps(services, separators=(",", ":")))
    if args.qa:
        print("change_kinds=" + json.dumps(sorted(change_kinds(paths)), separators=(",", ":")))
        artifacts = deliverable(paths)
        print("build_components=" + json.dumps(sorted(artifacts), separators=(",", ":")))
        print("build_services=" + json.dumps(sorted(artifacts.intersection(services)), separators=(",", ":")))
        print("runtime_changed=" + str(bool(artifacts or selected & {"contracts", "tooling"})).lower())
    else:
        native = native_affected(paths)
        for app in sorted(NATIVE_PACKAGES):
            print(f"has_{app}=" + str(app in native).lower())
        print("has_services=" + str(bool(services)).lower())
        print("has_java=" + str(bool(set(services) - PYTHON_SERVICES - {"identity-service"})).lower())
        print("has_frontend=" + str("frontend" in selected).lower())
        print("frontend_manager=" + ("npm" if "frontend" in selected else ""))


if __name__ == "__main__":
    main()
