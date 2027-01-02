# HM-64 — Local Postman and Newman smoke tests

This collection groups the current APIs by service and access level. It reuses the public reads, invalid requests and role denials from the existing functional and E2E suites. Mutating smoke requests are negative only and do not create reports. Start the target services with disposable local data and select only the folders appropriate to that stack.

```sh
npm ci --prefix tests/api-smoke
npm --prefix tests/api-smoke run smoke -- --list
npm --prefix tests/api-smoke run smoke -- Identity "Reports public"
npm --prefix tests/api-smoke run smoke -- "Reports user" "Analytics organization"
```

Import the consolidated collection and the local environment in Postman. Set access tokens in the local runtime environment after the normal OIDC PKCE login. Use separate tokens for the roles and target audiences indicated by the variable names. Never populate the committed environment templates. The QA template is a reference for a later authorized QA run. The Newman wrapper accepts loopback only, disables redirects and reports counts and case names without bodies, headers or tokens.

For the reproducible local Enrichment smoke, install the service dependencies, then run `python tests/api-smoke/run-enrichment-local.py`. It starts a disposable MongoDB and the actual Enrichment API on loopback. Its dedicated synthetic OIDC issuer signs short-lived ADMIN and USER tokens in memory, so the real API verifies signature, issuer, audience and role. It is not a QA identity check. The CI job runs this local smoke without deployment credentials.

Map has public viewport and density tests, including invalid input and invalid JWT. Organization has anonymous rejection across its route groups, membership and administration cases. Reports adds read-only moderation cases and rejects unauthorized organization ingestion. The owner folder only reads batches, exports and quota. Creating a batch or an export stays in the functional integration suite. Public and authenticated folders require the running services and role tokens; an unavailable endpoint or missing token fails the selected run. Live QA, browser PKCE, full endpoint acceptance and functional release evidence remain separate.

## Through the gateway

`run-gateway.py` runs the collection of the nine services with one address, the one of the gateway. The `… health` folders stay out, because those paths have no public route. The ingestion of the organizations is internal: with `--qa` the collection expects the 404 of the load balancer, and in the other runs the refusal of the service.

```sh
python tests/api-smoke/check-gateway-coverage.py     # every route of the gateway has a request
python tests/api-smoke/run-gateway.py                # the stack of scripts/candidate-stack.sh, with its candidate.env loaded
python tests/api-smoke/run-gateway.py --qa           # the deployed QA, with the QA_E2E_* accounts. Needs authorization
```

- The local run creates one organization and approves it with the ADMIN of the stack. In QA it creates nothing: give `ORGANIZATION_ID`, an approved organization of the `ORG` account.
- In QA the folders of an administrator run only with `QA_E2E_ADMIN_*`. Otherwise they are listed as not run, which is not a pass.
- `run.cjs --qa` accepts only the address of QA.
- "QA Candidate" runs the first two commands in its End-to-End job, for a promotion to `qa`.

## Recorded local evidence

2026-12-31, nine services of the sealed candidate, through the local gateway: **105 requests, 114 assertions, 0 failed**. The coverage check found a request for the 37 routes. QA is pending.
