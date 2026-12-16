"""Check an incremental release/prod-* pull request.

  check <prod> <merged> <qa>   every path the increment changes must be byte-identical to qa
  coverage                     what the four test categories exercise in the current tree (Markdown)

An increment carries reviewed QA content to prod in slices. A correction goes through dev and qa first.
"""
from pathlib import Path
import subprocess
import sys

SERVICES = ("identity-service", "reports-service", "search-service", "analytics-service")


def git(*args):
    return subprocess.check_output(["git", *args]).decode()


def check(prod, merged, qa):
    approved = {}
    for entry in git("ls-tree", "-r", "-z", qa).split("\0")[:-1]:
        meta, path = entry.split("\t", 1)
        mode, _, blob = meta.split()
        approved[path] = (mode, blob)
    fields = git("diff", "--raw", "--no-renames", "--no-abbrev", "-z", prod, merged, "--").split("\0")[:-1]
    changes = list(zip(fields[::2], fields[1::2]))
    if not changes:
        raise ValueError("The increment changes nothing")
    rejected = []
    for meta, path in changes:
        _, mode, _, blob, status = meta.split()
        if (path in approved) if status == "D" else (approved.get(path) != (mode, blob)):
            rejected.append(path)
    if rejected:
        raise ValueError("Content differs from qa:\n  " + "\n  ".join(rejected[:50]))
    return len(changes)


def coverage(root):
    """Mirrors the conditions of qa-candidate.yml: a service is runnable once its Dockerfile is in the tree."""
    has = lambda path: (root / path).is_file()
    identity, reports, search, analytics = (has(f"services/{name}/Dockerfile") for name in SERVICES)
    web = has("frontend/index.html")
    sources = [name for name in SERVICES[1:] if has(f"services/{name}/pom.xml")] + ["web"] * has("frontend/package.json")
    runnable = [name for name, ready in zip((*SERVICES, "web"), (identity, reports, search, analytics, web)) if ready]
    full = search and analytics and web
    categories = {
        "Unit": ["identity-service"] * identity + sources,
        "Functional": [name for name in runnable if name != "web"],
        "Load": ["Identity"] * identity + ["Reports"] * reports + ["Analytics"] * (reports and search and analytics),
        "End-to-End": ["Identity login"] * identity + ["Reports lifecycle"] * reports
                      + ["Search read"] * (search and not full) + ["Search, Analytics and web flows"] * full,
    }
    incomplete = [name for name in sources if name not in runnable]
    absent = [name for name in (*SERVICES, "web") if name not in runnable and name not in sources]
    return "\n".join(("### Increment test coverage", "",
                      *(f"- {name}: {', '.join(covered) or 'none'}" for name, covered in categories.items()),
                      f"- Incomplete, unit tests only: {', '.join(incomplete) or 'none'}",
                      f"- Not in this tree, not covered: {', '.join(absent) or 'none'}"))


def main():
    try:
        if len(sys.argv) == 5 and sys.argv[1] == "check":
            print(f"{check(*sys.argv[2:])} changed paths are identical to qa.")
        elif sys.argv[1:] == ["coverage"]:
            print(coverage(Path.cwd()))
        else:
            raise SystemExit(__doc__)
    except (ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Increment rejected: {error}") from error


if __name__ == "__main__":
    main()
