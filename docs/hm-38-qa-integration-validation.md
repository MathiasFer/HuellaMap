# HM-38 QA integration validation

Readiness of the final integration test (issue #52) against the deployed QA environment. It
states which test proves each acceptance criterion, in which of the four mandatory QA jobs it
runs, what must exist before it can pass, and how to run it.

Rules that apply to every row:

* Only a run against the deployed QA services is QA evidence. Mocked browsers
  (`tests/e2e/test_*_browser.py`) and isolated Testcontainers or Compose stacks prove code
  behaviour, not the QA environment, and are labelled **isolated** below.
* The live suites fail when an account, scope, route or service is missing; none of them passes
  by skipping a check.
* The live suites use only public HTTPS APIs and provisioned test accounts. They create reports
  with an `HM38-…` or `HM26-E2E` locality and close them before they finish. They change no AWS,
  Keycloak, DNS or Terraform state, and they do not start the outbox.

## Criteria and evidence

| Criterion | Live QA evidence | QA job | Isolated evidence (job) |
|---|---|---|---|
| Identity authentication and authorization | `tests/e2e/test_reports_api_e2e.py`: PKCE sign-in for two users, USER role, ownership 403, refresh revocation at logout. `test_qa_integration_e2e.py`: ORGANIZATION role, the `analytics-service-audience` scope, Analytics 401/403/200. | E2E | `tests/identity/test_realm_config.py` (Unit), `tests/identity/run-integration.sh` (Functional) |
| Reports lifecycle | `test_reports_api_e2e.py`: create with an image, private image, public listing, `/mine`, update, close | E2E | `qa-java-tests.py` Reports (Unit, Functional) |
| Reports read capacity | `tests/load/reports-api.js` | Load | — |
| Search API | `test_qa_integration_e2e.py`: anonymous search finds exactly the run's five reports, two updates leave one document with the newest version, closed reports leave Search | E2E | Search unit and `SearchServiceIT` (Unit, Functional) |
| Search frontend | `test_qa_integration_e2e.py`: `/reports?q=<nonce>` in the deployed web app shows the five results, not the Reports fallback | E2E | `test_search_browser.py` (mocked, not run in QA) |
| Analytics API | `test_qa_integration_e2e.py`: 401 anonymous, 403 USER, 200 ORGANIZATION; exactly five reports counted, all five closed after the closures | E2E | Analytics unit and ITs (Unit, Functional) |
| Analytics dashboard | `test_qa_integration_e2e.py`: ORGANIZATION signs in on the Keycloak form; `/analytics` filtered to the run's locality shows 5 reports | E2E | `test_analytics_browser.py` (mocked, not run in QA) |
| Kafka event propagation | `test_qa_integration_e2e.py`: a write in Reports reaches Search and Analytics only through the outbox and `reports.events` | E2E | `ReportsServiceIntegrationTest#publishesActualReportsEventsToSearchAndAnalytics` (Functional) |
| Consumer deduplication | `test_qa_integration_e2e.py`, aggregate only: after 12 events (5 created, 2 updates, 5 closures), Search holds one document per report and Analytics still counts 5, with no new quarantined event. Redelivering one event ID needs Kafka producer access, which QA does not expose. | E2E (aggregate) | `ReportProjectionServiceTest.duplicateEventIdIsNotAppliedTwice`, `SearchServiceIT.duplicatesIdenticalVersionsAndConflictsAreToldApart`, Analytics `ReportProjectionIT.duplicatesAndOlderVersionsDoNotChangeAnyFigure`, `N8nWebhookClientTest` (Unit, Functional) |
| n8n integration | Not observable from outside the private network. The live suite prints the report IDs and time window; an operator checks the receipts (below) and attaches the result. | Manual (after E2E) | `N8nAutomationEndToEndTest -Dhm43.e2e=true` (Functional), n8n `node --test` (Unit) |
| Android authenticated use | `tests/native/android_smoke.py --real-login` on a device or emulator | Manual: no device runner in QA | — |
| Windows authenticated use | `tests/native/windows_smoke.py --real-login` on Windows | Manual: no Windows runner in QA | `npm test --prefix apps/desktop` (Unit) |

Analytics publishes no cohort smaller than five reports (`privacy.minimumGroupSize`, for every
role), so the suite creates exactly five reports under a unique locality and asserts exact
figures. A suppressed answer fails the run after the propagation timeout.

## Accounts, roles and secrets

GitHub environment `qa` (secrets, never in the repository or the logs):

| Secret | Account | Realm roles | Used by |
|---|---|---|---|
| `QA_E2E_USER_A_USERNAME`, `QA_E2E_USER_A_PASSWORD` | report owner | USER only | both live suites, native `--real-login` |
| `QA_E2E_USER_B_USERNAME`, `QA_E2E_USER_B_PASSWORD` | second citizen | USER only (the 403 checks fail if it holds ORGANIZATION or ADMIN) | both live suites |
| `QA_E2E_ORG_USERNAME`, `QA_E2E_ORG_PASSWORD` | **new**: organization analyst | ORGANIZATION, **not** ADMIN (least privilege; the suite rejects ADMIN) | `test_qa_integration_e2e.py` |

All three accounts are distinct, enabled, have a verified email and no pending required action
(otherwise the Keycloak form does not redirect back). An administrator creates them and assigns
the roles in the QA realm. The tests never create accounts or roles in QA.

Optional variables: `QA_SEARCH_API_BASE_URL` and `QA_ANALYTICS_API_BASE_URL` if those APIs are
not served by the QA origin; `QA_PROPAGATION_TIMEOUT_SECONDS` (default 180).

## Prerequisites still missing in QA (observed 2026-12-13, read-only)

1. **Search and Analytics routes.** `GET /api/search/reports` and
   `GET /api/analytics/reports/summary` on `https://qa.huellamap.dynv6.net` answer `200 text/html`
   (the web app), so neither service is routed. Both services must be deployed in QA behind the
   gateway with their Kafka consumer groups.
2. **`analytics-service-audience` in the QA realm.** QA answers `invalid_scope` for it.
   `services/identity-service/realm/huellamap-realm.json` declares it as an optional scope of
   `huellamap-web`, `huellamap-android` and `huellamap-desktop`; the QA realm must be reconciled
   with it by its owner (HM-46 path), not by these tests.
3. **Outbox publishing in QA.** It is paused. Without it no event reaches Kafka and the Search
   and Analytics checks time out. Starting it is an operator decision outside HM-38.
4. **Reports on its live topology.** `env.tfvars` still keeps `reports_ecs` synthetic with
   `desired_count = 0`, and `QA_ECS_BINDINGS` / `PROJECTION_RDS_CA_SHA256` are not visible. The
   E2E job checks the serving tasks first.
5. **n8n in QA**, with the workflow imported and active and the Reports n8n adapter consuming,
   for the receipts check.
6. **The `QA_E2E_ORG_*` account and secrets** (above).
7. **Candidate admission.** The E2E job of `deploy-qa.yml` already has the step
   "Run live Search, Analytics, propagation and dashboard E2E (HM-38)". It runs only when the
   repository variable `QA_LIVE_INTEGRATION_E2E` is `true`, so it does not fail QA attempts
   before items 1–6 exist. After a first green manual run, set the variable. The owner of the
   release evidence then moves the five scopes from `unverified_live` to `e2e` in
   `scripts/release-evidence.py` and lifts the admission check that still rejects candidates
   building Search, Analytics, n8n or the web app. Until then a passing step is supporting
   evidence, not a release scope.

## Runtime changes made on 2026-12-13

- **Kafka mutual TLS** (`scripts/qa-kafka-mtls.sh`, rehearsed on an isolated broker first). The QA
  broker has an SSL listener on `10.10.10.10:9094` with `ssl.client.auth=required` and
  StandardAuthorizer. `CN=huellamap-qa-search` and `CN=huellamap-qa-analytics` may only read
  `reports.events` with their own group prefix. Verified: wrong group, other topic and no client
  certificate are rejected. PLAINTEXT 9092 is unchanged for the Reports producer and n8n until
  HM-47 gives them identities. CA and client material are SSM SecureStrings under
  `/huellamap/qa/kafka/`. Rollback: `qa-kafka-mtls.sh rollback`. `env.tfvars` moves both paused
  consumers to TLS; that takes effect only through the protected apply below.
- **n8n on RDS** (`scripts/qa-n8n-sqlite-to-postgres.sh`, `scripts/qa-n8n-cutover.sh`). The live
  instance runs on database `n8n` (TLS verify-full) with the same image, encryption key,
  credential and active workflow, now ID `f27cc3ed279a3e43`. Before the switch, with n8n stopped,
  the SQLite state matched the restored backup. SQLite is untouched; rollback is
  `qa-n8n-cutover.sh rollback /mnt/huellamap-data/hm38-n8n-cutover.20261213T131442Z`. The live
  workflow is still the HM-36 Header Auth version. The HM-37 JWT workflow is deployed with
  `deploy-n8n.sh` after setting `N8N_FUNCTION_ALLOW_BUILTIN=crypto` and `N8N_RUNNERS_ENABLED=true`.
- **Reports V3 validation** uses the QA-only Academy exception (temporary credentials, read-command
  allowlist, account check). It is not IAM-enforced read-only and is never used for PROD.

## Protected apply sequence (owner)

1. Merge the HM-38 PR into `dev`, then promote `dev` to `qa` by PR.
2. The push to `qa` starts the legacy `Deploy QA` run. It stops at "Select changes" before any
   change, because the diff builds Search, Analytics, n8n and the web app (item 7). This is
   expected and harmless.
3. `qa-ecs-terraform-release` accepts the projection Kafka TLS change only with the image
   unchanged and the consumer paused (`scripts/check-qa-ecs-release-plan.py`). It still needs a
   successful release-mode `Deploy QA` run, so item 7 must be resolved first.
   A changed Search or Analytics image follows the same tested image: the QA Candidate builds
   it once and records its `image_id`. `Deploy QA` pushes that archive, checks that the ECR
   config digest equals the `image_id`, and records the digest under `projections` in
   `release.json`. The `image_digest` pinned in `environments/qa/env.tfvars` is then set to that
   digest by a reviewed PR. The release plan accepts a projection image only when it equals that
   manifest digest.

   Rollout order. Image builds are not reproducible, so a rebuild never matches the pins:
   1. Dispatch `Deploy QA` with `stage_only=true` on the promoted commit X. It pushes and records
      the tested digests.
   2. Open a digest-pin PR that changes only `environments/qa/env.tfvars`, and promote it as Y.
      `Deploy QA` treats Y as a digest-pin promotion. It verifies the candidate evidence of its
      parent X and reuses X's immutable image tags. The PROD gate accepts that evidence only when
      the pin file is the sole difference.
   3. Run the protected `qa-ecs-terraform-release` with the stage-only run of X.
   4. Dispatch `Deploy QA` on Y. Its ECS readiness check then matches the running digests.
4. After the apply, check that the Search and Analytics tasks connect to 9094 with their
   identities. Then, separately approved: route exposure (`expose = true`), consumer activation,
   and the outbox.

## Keycloak and account setup

`scripts/hm38-qa-keycloak-setup.py` is run by an operator with QA Keycloak administration
rights. It asks for the admin credential with a hidden prompt (or reads
`QA_KEYCLOAK_ADMIN_USERNAME`/`QA_KEYCLOAK_ADMIN_PASSWORD`) and never prints passwords or tokens.

```sh
python scripts/hm38-qa-keycloak-setup.py --check --user-a <A> --user-b <B>   # report only
python scripts/hm38-qa-keycloak-setup.py --user-a <A> --user-b <B>
```

The second command:

* creates or repairs the `analytics-service-audience` client scope from the canonical realm
  file, with the `analytics-service` audience in access tokens only, never in ID tokens;
* adds the scope as optional to `huellamap-web`, `huellamap-android` and `huellamap-desktop`,
  and reports whether each stays public with PKCE S256, code flow only and its redirect URI;
* checks that USER A and USER B are enabled and verified, have no pending action and hold USER
  without ORGANIZATION or ADMIN;
* creates a disposable `hm38-e2e-org-…` account that has ORGANIZATION and not ADMIN, and sets
  `QA_E2E_ORG_USERNAME` and `QA_E2E_ORG_PASSWORD` in the GitHub `qa` environment through stdin;
* signs that account in with PKCE and checks the token audiences (access token: `reports-service`
  and `analytics-service`; ID token: no `analytics-service`), its roles, and refresh revocation at
  logout.

To revalidate later without creating anything, run:

```sh
python scripts/hm38-qa-keycloak-setup.py --validate-only --user-a <A> --user-b <B>
```

This finds the existing `hm38-e2e-org-*` account and signs it in through the three clients. It
binds no local port: the redirect is captured and not followed. Only if the account's password
is no longer known, `--rotate-org-password` resets it and replaces only `QA_E2E_ORG_PASSWORD`.
USER accounts with an unverified email are valid as long as the realm keeps `verifyEmail` off,
as the canonical realm does, and they have no `VERIFY_EMAIL` required action. No HuellaMap
component reads `email_verified`.

To retire the disposable account after HM-38, delete the user in Keycloak and both secrets.

## Commands

Live QA (from a workstation or the E2E job; Python 3.12 and Playwright 1.57 with Chromium):

```sh
export E2E_API_BASE_URL=https://qa.huellamap.dynv6.net
export IDENTITY_ISSUER=https://qa.huellamap.dynv6.net/auth/realms/huellamap
export IDENTITY_CLIENT_ID=huellamap-web IDENTITY_REDIRECT_URI=http://localhost:5173/oidc/callback
export IDENTITY_FORWARD_HEADERS=false
# plus QA_E2E_USER_A_*, QA_E2E_USER_B_* and QA_E2E_ORG_* from the qa environment
python3 tests/e2e/test_reports_api_e2e.py
python3 tests/e2e/test_qa_integration_e2e.py
k6 run -e BASE_URL=https://qa.huellamap.dynv6.net tests/load/reports-api.js
```

Both suites listen on `localhost:5173` for the PKCE callback; run them one after the other.

Native (manual; real packages, QA compiled in):

```sh
python tests/native/windows_smoke.py --installer apps/desktop/dist/HuellaMap-Setup-0.1.0-x64.exe --real-login
python tests/native/android_smoke.py --serial emulator-5554 \
    --apk apps/android/android/app/build/outputs/apk/debug/app-debug.apk --real-login
```

They read `QA_NATIVE_USERNAME`/`QA_NATIVE_PASSWORD`, or else `QA_E2E_USER_A_*`. The app builds
the PKCE request; the Keycloak form is filled in a host Chromium and the redirect is delivered
the way the operating system would (loopback request or Android intent).

n8n receipts, read-only, by an operator with access to the private QA n8n database, using the
report IDs the live suite prints:

```sql
SELECT r.aggregate_id, r.event_type, r.status, r.attempts, r.outcome, count(n.action) AS notifications
FROM automation.event_receipt r
LEFT JOIN automation.notification n USING (event_id)
WHERE r.aggregate_id IN (<report ids>)
GROUP BY r.event_id
ORDER BY r.occurred_at;
```

Expected: 12 rows (5 created, 2 updated, 5 closed), every one `COMPLETED` with one
notification. `event_id` is the receipt's primary key, so a redelivered event cannot add a row.

Isolated (Unit and Functional jobs; already wired in `deploy-qa.yml`, listed in
[hm-37-selective-delivery.md](hm-37-selective-delivery.md)).

## Pending blocker before PROD: ECS rollback

Observed 2026-12-14 in Deploy QA runs 49192740873 and 49197010974.

"Restore active release after failed deployment or QA gates" restores the EC2 baseline (frontend) and the SSM
`active` pointer. It does not move ECS services. Identity, Reports, Search and Analytics keep the revision the
protected Terraform release applied. The restore step's runtime verification then fails, because ECS does not run
the baseline digests.

Recovery in QA is a new Terraform release with the previous digests. PROD needs an ECS-aware rollback, or an
explicitly approved manual rollback procedure, before ECS services are promoted. This is tracked here and is not
part of the HM-38 QA fixes.

QA RDS schema: the Reports ECS task runs with `SPRING_FLYWAY_ENABLED=false`. On 2026-12-14 the owner approved
migrations V4–V8 and applied them once, through a one-off task cloned from the live service. A snapshot was taken
first. PROD needs the same explicit migration step before Reports moves to ECS there.
