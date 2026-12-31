"""Bind QA evidence to the exact manifest and require it at promotion."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

CATEGORIES = ("unit", "functional", "load", "e2e")
JOBS = (*CATEGORIES, "candidate", "runtime", "serving", "deploy", "live_load", "live_e2e")
POLICY = 4
# Pre-merge categories run in the QA Candidate workflow of the dev -> qa pull request.
CATEGORY_JOBS = {
    "unit": "Unit Tests", "functional": "Functional Tests", "load": "Load Tests", "e2e": "End-to-End Tests",
}
# Deploy QA consumes that evidence, deploys and runs live acceptance.
ACTIONS_JOBS = {
    "Verify approved candidate evidence", "Verify QA candidate ECS readiness", "Verify QA candidate serving tasks",
    "Live Load Acceptance", "Live E2E Acceptance", "Validate and activate release",
}
CANDIDATE_KEYS = {"run_id", "attempt", "tree", "head_sha", "sha256", "images", "frontend_sha256"}
BASE_SCOPES = {
    "unit": ["keycloak-config", "java", "n8n", "web", "desktop-routing"],
    "functional": ["isolated-reports", "isolated-keycloak", "isolated-kafka-projections", "isolated-n8n"],
    "load": ["candidate-reports-listing", "candidate-analytics-summary"],
    "e2e": ["candidate-oidc-pkce", "candidate-reports-lifecycle", "candidate-search-analytics-propagation",
            "candidate-web-search-and-dashboard"],
    "live_acceptance": ["live-reports-listing", "live-oidc-pkce", "live-reports-lifecycle", "live-web-smoke"],
    "unverified_live": ["search-api-and-browser", "analytics-api-and-dashboard", "kafka-propagation",
                        "n8n-delivery", "consumer-recovery-and-deduplication"],
}
BASE_SERVICES = {"identity-service", "reports-service"}
PROJECTIONS = {"analytics-service", "search-service"}
# HM-58: a release has none of them or all. Their live checks after a deployment are still pending.
EXTENDED = {"map-service", "organization-service", "scraper-service", "enrichment-service", "deduplication-service"}
EXTENDED_SCOPES = {
    "unit": ["new-services"], "functional": ["new-services"],
    "load": ["candidate-search", "candidate-map", "candidate-organization", "candidate-post-pipeline"],
    "e2e": ["candidate-direct-publication", "candidate-external-publication", "candidate-organization-batch-and-export"],
    "unverified_live": ["map", "organization", "external-posts"],
}


def validate_scope(manifest):
    names = [entry["name"] for entry in manifest["services"]]
    clean = manifest.get("deployment_target", {}).get("stack") == "clean-platform"
    if clean:
        projections = [entry["name"] for entry in manifest.get("projections", [])]
        if len(set(projections)) != len(projections) or set(projections) not in (PROJECTIONS, PROJECTIONS | EXTENDED):
            raise ValueError("Clean QA live evidence requires both projections, and none or all of the new services")
    if set(names) != BASE_SERVICES or len(names) != len(BASE_SERVICES) or not manifest.get("web" if clean else "frontend"):
        raise ValueError("Candidate has no complete approved live coverage profile")


def scopes(manifest):
    """What the evidence covers, and what nobody has checked live."""
    if not EXTENDED & {entry["name"] for entry in manifest.get("projections", [])}:
        return BASE_SCOPES
    return {name: [*covered, *EXTENDED_SCOPES.get(name, [])] for name, covered in BASE_SCOPES.items()}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def fingerprint(manifest):
    return hashlib.sha256(canonical({key: value for key, value in manifest.items()
                                    if key not in {"validated", "validated_at", "quality_gates"}})).hexdigest()


def config_hash(commit):
    paths = ["infrastructure/terraform", ".github/workflows", "scripts", "tests", "contracts", "compose.yaml",
             "automation/n8n", "services", "package.json", "package-lock.json", "nx.json", "frontend", "apps"]
    tree = subprocess.check_output(["git", "ls-tree", "-r", "-z", commit, "--", *paths])
    return hashlib.sha256(tree).hexdigest()


def tree_of(commit):
    return subprocess.check_output(["git", "rev-parse", f"{commit}^{{tree}}"], text=True).strip()


# A digest-pin promotion changes only this file and deploys the images tested for its parent.
PIN_FILE = "infrastructure/terraform/environments/qa/env.tfvars"


def changed_paths(tree, commit):
    return subprocess.check_output(["git", "diff", "--name-only", tree, commit], text=True).split()


# The only fields a digest-pin promotion may change: the image digests the plan checker binds.
PIN_FIELDS = {
    ("identity_qa_ecs", "digest"): "identity-service",
    ("reports_ecs_intermediary", "image_digest"): "reports-service",
    ("projection_ecs", "search", "image_digest"): "search-service",
    ("projection_ecs", "analytics", "image_digest"): "analytics-service",
}
PIN_VALUE = re.compile(r'^(\s*(\w+)\s*=\s*")(sha256:[0-9a-f]{64})("\s*)$')


def pins(text):
    """Approved digest pins of an env.tfvars text, and the text with their values masked."""
    path, found, masked = [], {}, []
    for line in text.splitlines():
        block = re.fullmatch(r"\s*(\w+)\s*=\s*\{\s*", line)
        match = PIN_VALUE.match(line)
        if block:
            path.append(block.group(1))
        elif line.strip() == "}":
            if not path:
                raise ValueError("Unbalanced digest pin file")
            path.pop()
        elif match and (*path, match.group(2)) in PIN_FIELDS:
            key = (*path, match.group(2))
            if key in found:
                raise ValueError("Duplicate digest pin")
            found[key] = match.group(3)
            line = match.group(1) + "PIN" + match.group(4)
        masked.append(line)
    if path or set(found) != set(PIN_FIELDS):
        raise ValueError("Digest pin file does not hold exactly the approved pins")
    return found, "\n".join(masked)


def file_at(revision):
    return subprocess.check_output(["git", "show", f"{revision}:{PIN_FILE}"], text=True)


def check_pin_promotion(old, new, digests):
    """Only approved digest fields change, and every pin equals the digest that is deployed."""
    previous, old_rest = pins(file_at(old))
    found, new_rest = pins(file_at(new))
    if changed_paths(old, new) != [PIN_FILE] or old_rest != new_rest:
        raise ValueError("A digest-pin promotion may change only the approved image digest fields")
    for key, service in PIN_FIELDS.items():
        if service in digests:
            if digests[service] != found[key]:
                raise ValueError(f"Pinned digest for {service} is not the staged release digest")
        elif found[key] != previous[key]:
            raise ValueError(f"{service} is not in this release; its pin must not change")


def deployed_digests(manifest):
    return {entry["name"]: entry["digest"] for entry in manifest["services"] + manifest.get("projections", [])}


def check_candidate(candidate):
    if (not isinstance(candidate, dict) or set(candidate) != CANDIDATE_KEYS
            or not re.fullmatch(r"[1-9][0-9]*", str(candidate["run_id"]))
            or not re.fullmatch(r"[1-9][0-9]*", str(candidate["attempt"]))
            or not all(re.fullmatch(r"[0-9a-f]{40}", candidate[key]) for key in ("tree", "head_sha"))
            or not all(re.fullmatch(r"[0-9a-f]{64}", candidate[key]) for key in ("sha256", "frontend_sha256"))
            or not all(re.fullmatch(r"sha256:[0-9a-f]{64}", value) for value in candidate["images"].values())):
        raise ValueError("Missing or malformed pre-merge candidate evidence")


def check_bundle(manifest, commit, candidate):
    """A web bundle published by this revision must be the bundle tested before the merge."""
    if manifest.get("deployment_target", {}).get("stack") == "clean-platform":
        raw = subprocess.check_output(["git", "show",
                                       f"{commit}:infrastructure/terraform/environments/targets.json"])
        if manifest["deployment_target"] != json.loads(raw)["qa"]:
            raise ValueError("Clean QA deployment target differs from the reviewed revision")
        web = manifest["web"]
        if (web["name"] != "web" or web["repository"] != "huellamap/web"
                or web["bundle_sha256"] != candidate["frontend_sha256"]
                or not re.fullmatch(r"sha256:[a-f0-9]{64}", web["digest"])
                or not re.fullmatch(r"sha256:[a-f0-9]{64}", web["image_config_digest"])
                or not re.fullmatch(r"[a-f0-9]{64}", manifest.get("terraform_inputs_sha256", ""))):
            raise ValueError("Invalid clean QA web or Terraform evidence")
        entries = manifest["services"] + manifest["projections"]
        if set(candidate["images"]) != {entry["name"] for entry in entries} or any(
                entry["image_config_digest"] != candidate["images"][entry["name"]] for entry in entries):
            raise ValueError("Clean QA deployed image configurations differ from the tested candidate")
        return
    frontend = manifest.get("frontend") or {}
    if f"releases/{commit}/" in frontend.get("key", "") and frontend.get("sha256") != candidate["frontend_sha256"]:
        raise ValueError("Released web bundle is not the tested candidate bundle")


def seal(manifest, commit, run_id, results, now, attempt="1", candidate=None):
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
    if not re.fullmatch(r"[1-9][0-9]*", attempt):
        raise ValueError("Invalid workflow attempt")
    check_candidate(candidate)
    check_bundle(manifest, commit, candidate)
    validate_scope(manifest)
    manifest["coverage"] = scopes(manifest)
    manifest["configuration_sha256"] = config_hash(commit)
    manifest["quality_gates"] = {
        **dict.fromkeys(CATEGORIES, "passed"),
        "source_commit": commit, "release_id": manifest["release_id"], "workflow_run_id": run_id,
        "workflow_run_attempt": attempt, "policy": POLICY, "candidate_sha256": fingerprint(manifest), "jobs": results,
        "candidate": candidate,
    }
    manifest["validated"] = True
    # The release manifest schema (scripts/lib/release.sh) accepts only YYYY-MM-DDTHH:MM:SSZ.
    manifest["validated_at"] = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def verify(manifest, attested, commit, run_id, now, target=None):
    if canonical(manifest) != canonical(attested):
        raise ValueError("Stored manifest differs from the originating workflow artifact")
    validate_scope(manifest)
    gates = manifest.get("quality_gates", {})
    if (manifest.get("environment") != "qa" or manifest.get("validated") is not True
            or manifest.get("source_commit") != commit or gates.get("source_commit") != commit
            or gates.get("release_id") != manifest.get("release_id") or str(gates.get("workflow_run_id")) != run_id
            or manifest.get("coverage") != scopes(manifest)
            or gates.get("policy") != POLICY or gates.get("candidate_sha256") != fingerprint(manifest)
            or manifest.get("configuration_sha256") != config_hash(commit)
            or not re.fullmatch(r"[0-9a-f]{64}", manifest.get("runtime_sha256", ""))
            or any(gates.get(gate) != "passed" for gate in CATEGORIES)
            or gates.get("jobs") != dict.fromkeys(JOBS, "success")):
        raise ValueError("Required exact candidate evidence is missing or invalid")
    check_candidate(gates.get("candidate"))
    if gates["candidate"]["tree"] != tree_of(commit):
        try:
            check_pin_promotion(gates["candidate"]["tree"], commit, deployed_digests(manifest))
        except (ValueError, subprocess.CalledProcessError) as error:
            raise ValueError(f"Pre-merge candidate evidence was produced for a different tree ({error})") from error
    check_bundle(manifest, commit, gates["candidate"])
    if target and manifest["configuration_sha256"] != config_hash(target):
        raise ValueError("Promotion configuration or tests differ from validated QA")
    validated = datetime.fromisoformat(manifest["validated_at"])
    if not timedelta(0) <= now - validated <= timedelta(days=30):
        raise ValueError("Candidate evidence is stale or dated in the future")


def verify_jobs(pages, attempt, category=None, prefix=""):
    jobs = [job for page in pages for job in page["jobs"]]
    # prefix: the caller job name GitHub puts before the jobs of a reusable workflow.
    names = {prefix + CATEGORY_JOBS[category]} if category else ACTIONS_JOBS
    for name in names:
        matches = [job for job in jobs if job["name"] == name]
        if len(matches) != 1 or any(
            job["status"] != "completed" or job["conclusion"] != "success"
            or str(job["run_attempt"]) != attempt for job in matches
        ):
            raise ValueError(f"Missing or unsuccessful GitHub Actions job: {name}")


def main():
    if len(sys.argv) in (5, 6) and sys.argv[1] == "verify-category":
        try:
            verify_jobs(json.loads(Path(sys.argv[4]).read_text(encoding="utf-8")),
                        sys.argv[3], sys.argv[2], *sys.argv[5:])
        except (OSError, ValueError, TypeError, KeyError) as error:
            raise SystemExit(f"Quality gate rejected: {error}") from error
        return
    if len(sys.argv) == 5 and sys.argv[1] == "pin-promotion":
        # pin-promotion <parent> <head> <deployed digests JSON object>
        try:
            check_pin_promotion(sys.argv[2], sys.argv[3], json.loads(sys.argv[4]))
        except (ValueError, TypeError, subprocess.CalledProcessError) as error:
            raise SystemExit(f"Digest-pin promotion rejected: {error}") from error
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("seal", "verify"))
    parser.add_argument("manifest", type=Path)
    parser.add_argument("commit")
    parser.add_argument("run_id")
    parser.add_argument("evidence")
    parser.add_argument("--attempt", required=True)
    parser.add_argument("--target")
    parser.add_argument("--jobs", type=Path)
    parser.add_argument("--candidate", type=Path)
    args = parser.parse_args()
    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        now = datetime.now(timezone.utc)
        if args.mode == "seal":
            candidate = json.loads(args.candidate.read_text(encoding="utf-8")) if args.candidate else None
            seal(manifest, args.commit, args.run_id, json.loads(args.evidence), now, args.attempt, candidate)
            args.manifest.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        else:
            attested = json.loads(Path(args.evidence).read_text(encoding="utf-8"))
            if not args.target or not args.jobs or manifest["quality_gates"]["workflow_run_attempt"] != args.attempt:
                raise ValueError("Missing promotion target or originating job attempt")
            verify(manifest, attested, args.commit, args.run_id, now, args.target)
            verify_jobs(json.loads(args.jobs.read_text(encoding="utf-8")), args.attempt)
    except (OSError, ValueError, TypeError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Release evidence rejected: {error}\n")


if __name__ == "__main__":
    main()
