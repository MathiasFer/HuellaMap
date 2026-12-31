# HuellaMap Reports Service

Reports Service is a Java 21 / Spring Boot 3.5 service that stores user-owned lost, sighted, found,
and adoption reports in the existing PostgreSQL/PostGIS data service. It reuses the HuellaMap Keycloak
realm and the `reports-service` JWT audience; it does not create an Identity API or database server.

## Runtime and persistence

- Service image contract: `reports-service`, container port `8080`, host binding `127.0.0.1:8082`,
  health endpoint `/actuator/health`. CI builds this directory as the existing immutable ECR image.
- PostgreSQL database and role: `reports`; PostGIS must already be enabled by the data instance.
- Flyway creates report, image metadata, field provenance, status history, locality, idempotency,
  AI rate-limit, and transactional outbox tables.
- Report locations are stored as PostGIS `geography(Point, 4326)`. Coordinates are rounded to
  three decimal places (roughly 100 m) before storage or public response, and the reported
  accuracy is never lower than 50 m.
- Images are stored as private S3 objects; PostgreSQL stores only the generated object key and
  metadata. Retrieval is owner/admin-authorized and never returns a public bucket URL.
- Kafka work is inserted in the same PostgreSQL transaction as report changes. A lease-based
  outbox publisher retries failed Kafka sends. One KRaft broker/partition and replication factor
  one are used for this academic deployment; retention defaults to seven days.

## API

All JSON uses camel-case field names. The JWT `sub` must be a UUID and is the only source of
`publisherId`; ownership fields supplied by clients are rejected. `ADMIN` is read from the signed
Keycloak realm role claim, never from request data.

| Method and path | Access | Behavior |
|---|---|---|
| `POST /api/reports` | `USER` | Multipart: required JSON part `report`; optional `image` part. Creates a published report. |
| `GET /api/reports` | Public | Lists unexpired published reports; supports `type`, `species`, `locality`, optional `nearLatitude`/`nearLongitude`/`radiusMeters`, `page`, and `size` (maximum 50). Nearby radius defaults to 5 km and is capped at 100 km. |
| `GET /api/reports/{id}` | Public for active reports | Reads a report; expired/closed details require owner or `ADMIN`. |
| `GET /api/reports/mine` | Authenticated | Lists the current user's reports. |
| `PATCH /api/reports/{id}` | Owner or `ADMIN` | Updates descriptive/location fields; latitude and longitude must be supplied together. |
| `POST /api/reports/{id}/close` | Owner or `ADMIN` | Closes as reunited, adopted, or expired; only `ADMIN` can remove a report. |
| `GET /api/reports/{id}/images/{imageId}` | Owner or `ADMIN` | Streams the private image with `nosniff` and `no-store` headers. |
| `POST /api/reports/analyze-image` | Authenticated | Returns non-binding image suggestions; user confirmation is required to publish them. |
| `GET /api/geocoding/search?q=...&limit=...` | Public | Returns address suggestions from the configured geocoding provider biased toward Ecuador. |
| `GET /api/geocoding/reverse?latitude=...&longitude=...` | Public | Returns the nearest address for a point, or `404` when none is available. |

Supported controlled values are `type`: `LOST`, `SIGHTED`, `FOUND`, `ADOPTION`; `species`: `DOG`,
`CAT`, `OTHER`; `sex`: `MALE`, `FEMALE`, `UNKNOWN`; and close reason: `REUNITED`, `ADOPTED`,
`EXPIRED`, `REMOVED`. Reports require size, age range, colors, and a factual description.
Coordinates and accuracy are optional. `validUntil` is optional on creation and defaults to
`REPORT_DEFAULT_EXPIRATION_DAYS` (30 days); an explicit value must be in the future. Contact
information, ownership, status, organization, image object keys, and privileged roles cannot be
assigned by clients.

## Location and address search

Reports accept manual localities without coordinates. When coordinates are supplied, the service
rounds them to roughly 100 m and never stores an accuracy below 50 m, protecting the public
location. Updates can set `clearCoordinates=true` to remove a previous point when the owner edits
the address without selecting a new location; combining it with new coordinates is rejected.

Address autocomplete and map reverse geocoding are proxied through this service so provider
credentials and CORS requirements stay server-side. The default provider is Photon
(`https://photon.komoot.io`). The public Komoot demo endpoint is best-effort: it has no availability
guarantee and may throttle or ban extensive use. For QA or production traffic, point
`GEOCODING_BASE_URL` at a self-hosted or contracted Photon-compatible service and set
`GEOCODING_API_KEY` when the provider requires it. Configure `GEOCODING_ENABLED`,
`GEOCODING_BASE_URL`, `GEOCODING_API_KEY`, `GEOCODING_TIMEOUT_MS`,
`GEOCODING_CACHE_TTL_SECONDS`, `GEOCODING_MAX_RESULTS`, `GEOCODING_USER_AGENT`, and
`REPORT_DEFAULT_EXPIRATION_DAYS` as needed.

## Authentication

Configure the exact environment's Keycloak issuer, JWKS endpoint, and `reports-service` audience.
The resource server verifies the RSA/JWKS signature, issuer, expiration/not-before timestamps,
UUID `sub`, and required audience. Only `USER`, `ADMIN`, `ORGANIZATION`, and `ORGANIZATION_SERVICE`
realm roles are mapped to Spring authorities. The public list contains only active, unexpired reports; user-specific
operations require a validated access token.

In the deployed application Compose network, configure the issuer as the public Keycloak realm
URL (the value in the JWT `iss`) and the JWKS endpoint as
`http://identity-service:8080/auth/realms/huellamap/protocol/openid-connect/certs`. Keeping JWKS
retrieval on the existing internal Compose network avoids requiring outbound NAT from the
application instance.

## Reports of an organization batch

`POST /api/reports/organization-reports` creates one report for each call of the Organization Service (HM-81). The normal
`POST /api/reports` does not change.

- **Access.** Only the realm role `ORGANIZATION_SERVICE`, which is for the service account and never for people. That account
  can do nothing else here except read what is public. `ADMIN` also receives 403. Reports trusts the Organization Service for
  the membership and the approval of the organization.
- **Idempotency.** `Idempotency-Key` is a UUID, stable for each row. The key, the report and its event are stored together.
  The same key and content return the original report (200, and 201 the first time), also after it was edited, closed or
  expired. Another content with that key gives 409, and an invalid report (422) does not use the key.
- **Attribution.** The member owns the report, with the usual rules. The organization is stored in `organization_report` and
  is not in public answers, events or logs. The history says that the report came from a batch.
- **Errors.** `{"code": …, "errors": [{"field": …, "code": …}]}`, never with the value.

**The route is not public.** The nginx of the platform and the public load balancer answer 404, and the HTTP API does not list it.
The role protects it also inside the network.

HM-68 adds the role and the service account to the realm, disabled until its secret exists, and a private listener for this call
([details](../../docs/hm-68-qa-integration.md)). It is not deployed yet.

## Images and optional Groq vision

The report upload still accepts JPEG, PNG, and WebP up to 5 MiB and 20 megapixels. An explicit
action in the Spanish report form starts optional analysis. This is independent of consent to
publish the photograph. Manual report creation and readiness do not depend on Groq.

POST /api/reports/analyze-image requires a Reports access token. Reports validates the multipart
file and removes metadata before the analysis path checks decoded dimensions (up to 8192 per
side). The analysis copy is converted to metadata-free JPEG, at most 1024 pixels per side.
Groq receives only the in-memory image copy, with no S3 URLs, report metadata, or user identity.

The existing default model is qwen/qwen3.8-27b. Its Groq Chat Completions request uses strict JSON
Schema and disables reasoning. Other configured models use JSON Object mode and must support
image inputs and JSON mode. The adapter validates the result regardless of mode. Suggestions
are requested in Spanish, with existing enum identifiers, bounded values, and human review
required. Unknown descriptions and size can be null, age is left for manual entry, and sex
remains UNKNOWN. Breed is optional and is suggested only when supported by visible characteristics.
A clear mixed-breed suggestion can be Mestizo; Sin identificar and inapplicable results become null.
The user must choose to apply a breed suggestion. A no-animal result carries no suggestions.
Flyway V5 adds a nullable breed column. Existing reports keep their current data. To clear a
previously recorded breed, send an empty breed string in PATCH; omitting it preserves the value.
 Review the [Groq vision guide](https://console.groq.com/docs/vision) and [structured output guide](https://console.groq.com/docs/structured-outputs).

### Local configuration

Set LOCAL_GROQ_ENABLED=true and LOCAL_GROQ_API_KEY in the ignored root .env for root Compose.
LOCAL_GROQ_MODEL is optional. The standalone Reports Compose uses GROQ_ENABLED, GROQ_API_KEY,
and GROQ_MODEL. Recreate the Reports container after local configuration changes.

```powershell
docker compose up -d --no-deps --build reports-service
```

Keep API keys server-side. For QA keep the existing Reports SecureString bundle and its existing
GROQ_ENABLED, GROQ_API_KEY, GROQ_MODEL, and GROQ_MAX_REQUESTS_PER_HOUR names. Deployment does not
require secret rotation. Confirm the model and schema support in that account with one
controlled inference after deploying. Do not include credentials, photo data, or provider
response bodies in logs.

### Resilience and telemetry

| Environment variable | Default | Behavior |
|---|---|---|
| GROQ_MAX_REQUESTS_PER_HOUR | 10 | PostgreSQL limit per authenticated subject |
| GROQ_CONNECT_TIMEOUT | 3s | Transport connection timeout |
| GROQ_ATTEMPT_TIMEOUT | 8s | Timeout including reading the response body, then cancel the exchange |
| GROQ_TOTAL_TIMEOUT | 20s | Deadline shared by preparation, attempts and retry delay |
| GROQ_MAX_ATTEMPTS | 2 | At most one additional attempt |
| GROQ_RETRY_DELAY | 250ms | Delay for eligible transient errors without provider guidance |
| GROQ_CONCURRENCY | 2 | Zero-queue semaphore per instance |
| GROQ_WINDOW_SIZE | 10 | Request-attempt window |
| GROQ_MINIMUM_CALLS | 5 | Minimum recorded attempts before opening |
| GROQ_FAILURE_THRESHOLD | 50 | Percent failed |
| GROQ_OPEN_DURATION | 30s | Wait before the next request can probe |
| GROQ_HALF_OPEN_CALLS | 2 | Maximum probes before the next state decision |

Transport failures, timeouts, and selected HTTP 5xx statuses may be retried within the remaining
budget. HTTP 429 may be retried only with valid Retry-After guidance that fits the deadline.
Invalid credentials, invalid output and other non-transient rejections are not retried. Local
validation, local limits and bulkhead refusals do not affect circuit health. An unavailable
provider returns a safe 503 so the user can continue manually.

Micrometer instruments are under reports.image.analysis: requests by outcome, provider.latency
by outcome, circuit.state, circuit.transitions, retries, rate.rejected, and fallback by reason
(including timeout and bulkhead). The existing Actuator health and readiness exposure is
unchanged. Collect these measurements internally through the configured registry; for local
inspection the standard Actuator metrics endpoint can be opted in behind existing authentication.

### Validation

Run Reports tests with Maven Wrapper or Nx. The provider suite uses loopback HTTP and a
simulated connection timeout, while the resilience burst holds two mock calls and submits 100
additional callers. The browser regression requires the default root stack with image analysis
disabled and the Playwright setup in docs/reports-photo-validation.md.

```powershell
npx.cmd nx run reports-service:test --skip-nx-cache
npx.cmd nx run-many -p frontend -t test lint build --skip-nx-cache
py tests/e2e/test_optional_image_analysis_browser.py
```

## External posts

Reports can receive posts that Deduplication assessed. It is disabled by default. See
[External reports](../../docs/external-reports.md).

## Kafka and n8n

`ReportCreated`, `ReportUpdated`, and `ReportClosed` events are written to `outbox_event` in the
same transaction as the report mutation. The publisher claims events with a database lease and
retries failures without blocking the user request. The event publisher and n8n consumer are
disabled by default (`N8N_ENABLED=false`), so new events remain durable and unpublished in
PostgreSQL's outbox instead of accumulating against Kafka's finite retention. When deliberately
enabled, the publisher drains the outbox and the consumer forwards a sanitized envelope to the
internal webhook.

The consumer makes one inline webhook attempt per Kafka record, so n8n never blocks the partition.
A failure is stored in PostgreSQL `failed_event` (full message, event ID, type, attempts, failure
kind, last error) and `FailedEventRecovery` retries due rows in batches (HM-43):

- UNAVAILABLE (n8n stopped, starting, unreachable, 404/409/502/503/504): capped exponential backoff,
  never consumes attempts, never dead-letters.
- TRANSIENT (500 `action_failed`, other 5xx, 408/425/429, unconfirmed 2xx): consumes one of
  `N8N_MAX_ATTEMPTS` (5); delays double from `N8N_FAILED_EVENT_RETRY_MS`; the last failure sets
  `dead_lettered_at`.
- PERMANENT (other 4xx, unsupported schema version) and MALFORMED records: dead-lettered at once.

Dead letters are re-scheduled by an operator (see the
[n8n automation runbook](../../docs/n8n-automation-runbook.md)). If the database is unavailable
after a successful webhook call, the Kafka offset is not committed and the broker redelivers the
event. Delivery is at-least-once; n8n deduplicates the stable event ID durably, so a redelivery does
not repeat the automation effect.

The webhook receives the event ID in `Idempotency-Key` and an HS256 bearer token (5 minutes) signed
with `N8N_WEBHOOK_SECRET` (at least 32 characters) that binds the event ID and the SHA-256 of the
body. The raw secret is never sent and nothing is logged beyond the event ID and the failure kind.
Only `reportId`, `schemaVersion`, `type`, `species`, `reason`, `status`, and `closureReason` are
forwarded. Photographs, object keys, signed URLs, access tokens, descriptions, contact data, and
precise private coordinates are never sent. A 2xx counts only when n8n confirms `accepted: true`
for the same event ID.

[`automation/n8n/huellamap-report-webhook.json`](../../automation/n8n/huellamap-report-webhook.json)
  is the versioned, inactive workflow with a JWT-authenticated production webhook, PostgreSQL
  deduplication, Spanish summaries, report-type branching and update/closure handling. The
  reproducible import and activation script is
[`automation/n8n/import-workflow.mjs`](../../automation/n8n/import-workflow.mjs). The n8n editor and
webhook must be private; any non-loopback `N8N_WEBHOOK_URL` must use HTTPS except for the explicit
local Compose internal-network opt-in. QA and Production deployment remain deferred; no n8n SSM
secret bundle or security-group rule is created by the Reports provisioning script.

## Local environment

The local Compose project is isolated as `huellamap-reports-local`; all published ports bind to
loopback. Example credentials are disposable and must never be reused in QA/PROD.

From the repository root in PowerShell:

```powershell
Copy-Item services/reports-service/.env.example services/reports-service/.env
docker compose --env-file services/reports-service/.env -f services/reports-service/compose.yaml up --build -d
docker compose --env-file services/reports-service/.env -f services/reports-service/compose.yaml ps
Invoke-RestMethod http://127.0.0.1:8082/actuator/health
```

The default local stack provides PostGIS, Keycloak with the checked-in HuellaMap realm, single-node
Kafka, and a local-only S3-compatible Moto service. n8n is not started unless the `automation`
profile is explicitly selected; a non-empty local `N8N_ENCRYPTION_KEY` is required. The Moto service
is for development/testing only; QA and PROD use private AWS S3 buckets. To stop the stack without
deleting data, use the same Compose command with `down`; add `--volumes` only when intentionally
removing disposable local state.

## Tests and CI

Run the Java unit, JWT-signature/claims, image-sanitization, and real PostGIS/API integration tests
from the repository root:

```powershell
mvn -B -f services/reports-service/pom.xml verify
docker compose --env-file services/reports-service/.env.example -f services/reports-service/compose.yaml config -q
```

The integration test requires Docker and uses an isolated PostGIS Testcontainer with disposable
data. The GitHub Actions Java job runs `mvn verify`; the QA deployment workflow additionally requires
Unit/Functional tests before deployment, then runs the 20-VU/60-second Load gate and authenticated
PKCE/API E2E gate after deployment. The E2E gate first verifies direct ALB origin TLS and fails
before loading test-user credentials if origin TLS is missing or invalid. Production promotion
requires the exact QA release manifest and a successful matching QA workflow run.

## QA preparation and required permissions

The existing database secret is `/huellamap/qa/data/postgres/reports-password`. The provisioning
script reads and reuses it; it never creates or overwrites that database credential. The owner can
prepare the QA S3 bucket and Reports Service SecureString with:

```powershell
.\scripts\provision-reports-service.ps1 `
  -Environment qa `
  -AwsProfile huellamap-qa `
  -DataHost 10.10.10.10 `
  -IssuerUri https://qa.huellamap.dynv6.net/auth/realms/huellamap
```

If `GROQ_API_KEY` is present in the local PowerShell process environment, the provisioning script
uses it without printing it; otherwise it reuses the existing bundle key or prompts securely. With
a key, it confirms that the selected model is available to that account before writing the bundle.
Groq documents `qwen/qwen3.8-27b` as accepting text+image inputs and JSON mode. The script enforces
AWS account `485209667102`, creates a private SSE-S3 bucket with public access blocked and TLS-only
bucket policy, and safely refreshes the app bundle only if its Reports DB password matches the
existing data SecureString:

- `/huellamap/qa/app/secrets/reports-service` — app DB/Kafka/OIDC/S3/Groq runtime settings.

It does not run Terraform, attach IAM policies, deploy n8n, or deploy this service. The Reports EC2
role must have `ssm:GetParameter` and required SecureString decrypt access for the app bundle, and
bucket-scoped `s3:GetObject`, `s3:PutObject`, and `s3:DeleteObject` for report images. Terraform only
reuses the existing `LabInstanceProfile`; it does not define those IAM policies. QA
provisioning/deployment requires owner authorization; this task performs no AWS mutations.
