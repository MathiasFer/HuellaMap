"""Bind QA evidence to the exact manifest and require it at promotion."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess

CATEGORIES = ("unit", "functional", "load", "e2e")
JOBS = (*CATEGORIES, "runtime", "deploy")
POLICY = 2
ACTIONS_JOBS = {
    "Required Unit gate", "Required Functional gate", "Required 20-VU / 60-second Load gate",
    "Required authenticated Reports API E2E gate", "Verify QA candidate image digests",
    "Validate and activate release",
}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def fingerprint(manifest):
    return hashlib.sha256(canonical({key: value for key, value in manifest.items()
                                    if key not in {"validated", "validated_at", "quality_gates"}})).hexdigest()


def config_hash(commit):
    paths = ["infrastructure/terraform", ".github/workflows", "scripts", "tests", "contracts", "compose.yaml",
             "automation/n8n", "services/identity-service/realm", "package.json", "package-lock.json", "nx.json",
             "frontend"]
    tree = subprocess.check_output(["git", "ls-tree", "-r", "-z", commit, "--", *paths])
    return hashlib.sha256(tree).hexdigest()


def seal(manifest, commit, run_id, results, now, attempt="1"):
    if set(results) != set(JOBS) or any(results[job] != "success" for job in JOBS):
        raise ValueError("Missing, skipped or unsuccessful candidate job")
    if manifest.get("environment") != "qa" or manifest.get("source_commit") != commit:
        raise ValueError("Candidate is not from this QA revision")
    if not commit or not re.fullmatch(r"[0-9a-f]{40}", commit) or not re.fullmatch(r"[1-9][0-9]*", run_id):
        raise ValueError("Invalid source revision or workflow run")
    if manifest.get("validated") is not False:
        raise ValueError("Only an unvalidated build manifest can be sealed")
    if not re.fullmatch(r"[0-9a-f]{64}", manifest.get("runtime_sha256", "")):
        raise ValueError("Missing QA runtime fingerprint")
    manifest["configuration_sha256"] = config_hash(commit)
    manifest["quality_gates"] = {
        **dict.fromkeys(CATEGORIES, "passed"),
        "source_commit": commit, "release_id": manifest["release_id"], "workflow_run_id": run_id,
        "workflow_run_attempt": attempt, "policy": POLICY, "candidate_sha256": fingerprint(manifest), "jobs": results,
    }
    manifest["validated"] = True
    manifest["validated_at"] = now.isoformat()


def verify(manifest, attested, commit, run_id, now, target=None):
    if canonical(manifest) != canonical(attested):
        raise ValueError("Stored manifest differs from the originating workflow artifact")
    gates = manifest.get("quality_gates", {})
    if (manifest.get("environment") != "qa" or manifest.get("validated") is not True
            or manifest.get("source_commit") != commit or gates.get("source_commit") != commit
            or gates.get("release_id") != manifest.get("release_id") or str(gates.get("workflow_run_id")) != run_id
            or gates.get("policy") != POLICY or gates.get("candidate_sha256") != fingerprint(manifest)
            or manifest.get("configuration_sha256") != config_hash(commit)
            or not re.fullmatch(r"[0-9a-f]{64}", manifest.get("runtime_sha256", ""))
            or any(gates.get(gate) != "passed" for gate in CATEGORIES)
            or gates.get("jobs") != dict.fromkeys(JOBS, "success")):
        raise ValueError("Required exact candidate evidence is missing or invalid")
    if target and manifest["configuration_sha256"] != config_hash(target):
        raise ValueError("Promotion configuration or tests differ from validated QA")
    validated = datetime.fromisoformat(manifest["validated_at"])
    if not timedelta(0) <= now - validated <= timedelta(days=30):
        raise ValueError("Candidate evidence is stale or dated in the future")


def verify_jobs(pages, attempt):
    jobs = [job for page in pages for job in page["jobs"]]
    for name in ACTIONS_JOBS:
        matches = [job for job in jobs if job["name"] == name]
        if len(matches) != 1 or any(
            job["status"] != "completed" or job["conclusion"] != "success"
            or str(job["run_attempt"]) != attempt for job in matches
        ):
            raise ValueError(f"Missing or unsuccessful GitHub Actions job: {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("seal", "verify"))
    parser.add_argument("manifest", type=Path)
    parser.add_argument("commit")
    parser.add_argument("run_id")
    parser.add_argument("evidence")
    parser.add_argument("--attempt", required=True)
    parser.add_argument("--target")
    parser.add_argument("--jobs", type=Path)
    args = parser.parse_args()
    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        now = datetime.now(timezone.utc)
        if args.mode == "seal":
            seal(manifest, args.commit, args.run_id, json.loads(args.evidence), now, args.attempt)
            args.manifest.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        else:
            attested = json.loads(Path(args.evidence).read_text(encoding="utf-8"))
            if not args.target or not args.jobs or manifest["quality_gates"]["workflow_run_attempt"] != args.attempt:
                raise ValueError("Missing promotion target or originating job attempt")
            verify(manifest, attested, args.commit, args.run_id, now, args.target)
            verify_jobs(json.loads(args.jobs.read_text(encoding="utf-8")), args.attempt)
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(1, f"Release evidence rejected: {error}\n")


if __name__ == "__main__":
    main()
