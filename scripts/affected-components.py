"""Classify repository changes using deterministic service and shared-input rules."""
import argparse
import json
import subprocess

SERVICES = {"identity-service", "reports-service", "search-service", "analytics-service"}
PROJECTIONS = {"reports-service", "search-service", "analytics-service", "n8n"}
RUNTIME = SERVICES | {"frontend"}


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


def affected(paths):
    result = set()
    for path in paths:
        parts = path.split("/")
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
            result.update(PROJECTIONS | {"contracts"})
        elif path.startswith("contracts/openapi/"):
            result.update(SERVICES | {"frontend", "contracts"})
        elif path.startswith("infrastructure/terraform/"):
            result.add("terraform")
        elif path.startswith("tests/identity/"):
            result.update({"identity-service", "reports-service", "tooling"})
        elif path.startswith(("scripts/", "tests/", ".github/", "infrastructure/storage-broker/")) or path in {
            "compose.yaml", "nx.json", "package.json", "package-lock.json", ".env.example",
        }:
            result.update(RUNTIME | {"n8n", "contracts", "tooling"})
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
            if not path.startswith(f"services/{parts[1]}/src/test/"):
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("head")
    parser.add_argument("--qa", action="store_true", help="Use the exact deployed base instead of the merge base.")
    args = parser.parse_args()
    comparison = [args.base, args.head] if args.qa else [f"{args.base}...{args.head}"]
    names = subprocess.check_output(["git", "diff", "--no-renames", "--name-only", "-z", *comparison, "--"])
    paths = names.decode().strip("\0").split("\0") if names else []
    selected = affected(paths)
    services = sorted(selected & SERVICES)
    print("components=" + json.dumps(sorted(selected), separators=(",", ":")))
    print("services=" + json.dumps(services, separators=(",", ":")))
    if args.qa:
        print("change_kinds=" + json.dumps(sorted(change_kinds(paths)), separators=(",", ":")))
        artifacts = deliverable(paths)
        print("build_components=" + json.dumps(sorted(artifacts), separators=(",", ":")))
        print("build_services=" + json.dumps(sorted(artifacts & SERVICES), separators=(",", ":")))
        print("runtime_changed=" + str(bool(artifacts or selected & {"contracts", "tooling"})).lower())
    else:
        native = native_affected(paths)
        for app in sorted(NATIVE_PACKAGES):
            print(f"has_{app}=" + str(app in native).lower())
        print("has_services=" + str(bool(services)).lower())
        print("has_java=" + str(bool(set(services) - {"identity-service"})).lower())
        print("has_frontend=" + str("frontend" in selected).lower())
        print("frontend_manager=" + ("npm" if "frontend" in selected else ""))


if __name__ == "__main__":
    main()
