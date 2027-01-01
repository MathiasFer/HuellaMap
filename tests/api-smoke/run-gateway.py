"""Runs the collection through the gateway, with one address for every service. Health endpoints have no route, so their folders stay out.

    python tests/api-smoke/run-gateway.py         the disposable stack of a candidate. Load its candidate.env first
    python tests/api-smoke/run-gateway.py --qa    the deployed QA, with the QA_E2E_* accounts. The folders of an administrator run only
                                                  with QA_E2E_ADMIN_*, and are listed when they do not run. ORGANIZATION_ID: an organization
                                                  of the ORG account
"""
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "tests/e2e"))
TOKENS = {"REPORTS_TOKEN": ("USER_A", "reports"), "REPORTS_ADMIN_TOKEN": ("ADMIN", "reports"),
          "ANALYTICS_USER_TOKEN": ("USER_A", "analytics"), "ANALYTICS_ORG_TOKEN": ("ORG", "analytics"),
          "ORGANIZATION_TOKEN": ("USER_A", "organization"), "ORGANIZATION_USER_TOKEN": ("USER_A", "organization"),
          "ORGANIZATION_OWNER_TOKEN": ("ORG", "organization"), "ORGANIZATION_ADMIN_TOKEN": ("ADMIN", "organization"),
          "ENRICHMENT_USER_TOKEN": ("USER_A", "enrichment"), "ENRICHMENT_ADMIN_TOKEN": ("ADMIN", "enrichment"),
          "DEDUPLICATION_USER_TOKEN": ("USER_A", "deduplication"), "DEDUPLICATION_ADMIN_TOKEN": ("ADMIN", "deduplication")}


def plan(collection, accounts, organization=True):
    """The folders that the known accounts can run, the ones that they cannot, and the tokens."""
    runs, skipped, needed = [], [], set()
    for folder in collection["item"]:
        if folder["name"].endswith(" health"):
            continue
        keys = {item["request"]["auth"]["bearer"][0]["value"].strip("{}") for item in folder["item"]
                if item["request"]["auth"]["type"] == "bearer"} - {"INVALID_TOKEN"}
        if all(TOKENS[key][0] in accounts for key in keys) and (organization or folder["name"] != "Organization owner"):
            runs.append(folder["name"])
            needed |= keys
        else:
            skipped.append(folder["name"])
    return runs, skipped, needed


def main():
    live = sys.argv[1:] == ["--qa"]
    if sys.argv[1:] and not live:
        raise SystemExit("The only option is --qa")
    collection = json.loads((HERE / "huellamap.postman_collection.json").read_text(encoding="utf-8"))
    accounts = {name for name in ("USER_A", "ORG", "ADMIN") if os.environ.get(f"QA_E2E_{name}_USERNAME")}
    runs, skipped, needed = plan(collection, accounts, not live or "ORGANIZATION_ID" in os.environ)
    if skipped and not (live and "ADMIN" not in accounts and accounts == {"USER_A", "ORG"}):
        raise SystemExit("An account is missing for: " + ", ".join(skipped))
    if live:
        import test_qa_new_services_e2e as qa
        origin = qa.live.https_base("E2E_API_BASE_URL", "https://qa.huellamap.dynv6.net")
        with qa.sign_in(origin) as token:
            tokens = {key: token(*TOKENS[key]) for key in sorted(needed)}
            code = newman(runs, origin, tokens, ["--qa"], INTERNAL_ROUTES_HIDDEN="true")
    else:
        import test_integrated_services_e2e as local
        origin = os.environ["CANDIDATE_ORIGIN"]
        made = own_organization(local)
        code = newman(runs, origin, {key: local.token(*TOKENS[key]) for key in needed},
                      [], NODE_EXTRA_CA_CERTS=os.environ["SSL_CERT_FILE"], ORGANIZATION_ID=made["id"])
    print("Not run, without an account or organization for them:", ", ".join(skipped) or "none")
    return code


def own_organization(local):
    """An approved organization of the ORG account. A test that ran before may have left one."""
    mine = local.expect(200, "GET", "/api/organizations/mine", "ORG", service="organization")
    made = mine[0] if mine else local.expect(201, "POST", "/api/organizations", "ORG", {
        "name": f"Refugio {local.RUN}", "kind": "SHELTER", "locality": "Quito", "about": "Organización de prueba"}, "organization")
    if made["status"] != "APPROVED":
        local.expect(200, "PUT", f"/api/organizations/admin/{made['id']}/status", "ADMIN", {"status": "APPROVED", "reason": "Prueba"},
                     "organization")
    return made


def newman(runs, origin, tokens, options, **extra):
    bases = {f"{name}_BASE": origin for name in ("IDENTITY", "REPORTS", "SEARCH", "ANALYTICS", "SCRAPER", "ENRICHMENT", "DEDUPLICATION",
                                                 "MAP", "ORGANIZATION")}
    return subprocess.run(["node", str(HERE / "run.cjs"), *options, *runs], env={**os.environ, **bases, **tokens, **extra}).returncode


if __name__ == "__main__":
    sys.exit(main())
