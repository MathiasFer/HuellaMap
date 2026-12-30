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

Map has public viewport and density tests, including invalid input and invalid JWT. Organization has anonymous rejection across its route groups, membership and administration cases. Reports adds read-only moderation cases and rejects unauthorized organization ingestion. Authenticated organization batch, export and webhook behavior stays in the functional integration suite until disposable data and cleanup are available for Newman. Public and authenticated folders require the running services and role tokens; an unavailable endpoint or missing token fails the selected run. Live QA, browser PKCE, full endpoint acceptance and functional release evidence remain separate.

## Recorded local evidence

Newman passed 21 requests and 29 assertions across Identity, public Reports, Scraper, public Deduplication, and the Enrichment public, ADMIN and denied USER folders. Reports and Deduplication used disposable Compose services and locally available images. Search, Analytics, authenticated Reports and authenticated Deduplication folders are defined but were not run in this rehearsal.

Run the new local groups with `npm --prefix tests/api-smoke run smoke -- "Map public" "Organization anonymous" "Reports external moderation anonymous"`. Role-restricted folders require the corresponding audience-specific environment tokens. The QA route matrix remains pending verified routing for the extended candidate.
