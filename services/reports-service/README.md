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
UUID `sub`, and required audience. Only `USER`, `ADMIN`, and `ORGANIZATION` realm roles are mapped
to Spring authorities. The public list contains only active, unexpired reports; user-specific
operations require a validated access token.

In the deployed application Compose network, configure the issuer as the public Keycloak realm
URL (the value in the JWT `iss`) and the JWKS endpoint as
`http://identity-service:8080/auth/realms/huellamap/protocol/openid-connect/certs`. Keeping JWKS
retrieval on the existing internal Compose network avoids requiring outbound NAT from the
application instance.

## Images and optional Groq vision

Uploads accept JPEG, PNG, or WebP only; the maximum is 5 MiB and 20 megapixels. The service
validates file signatures and dimensions, removes JPEG EXIF/XMP/comment segments, PNG EXIF/text
metadata, and WebP EXIF/XMP chunks, and only then stores or sends image bytes to Groq. `POST
/api/reports/analyze-image` returns suggestions only, always marks them for human review, and is
limited per authenticated subject using PostgreSQL (default 10 requests/hour). Image analysis is
off unless `GROQ_ENABLED=true` and `GROQ_API_KEY` is configured. The model defaults to
`qwen/qwen3.8-27b`; verify the model is enabled for the selected Groq account before enabling it.
Manual report creation never depends on Groq.

## Kafka and n8n

`ReportCreated`, `ReportUpdated`, and `ReportClosed` events are written to `outbox_event` in the
same transaction as the report mutation. The publisher claims events with a database lease and
retries failures without blocking the user request. The event publisher and n8n consumer are disabled by default (`N8N_ENABLED=false`), so new events
remain durable and unpublished in PostgreSQL's outbox instead of accumulating against Kafka's
finite retention. When deliberately enabled, the publisher drains the outbox and the consumer
retries delivery until the internal HTTPS webhook succeeds, then records the event ID. Existing
Kafka records are not marked in `processed_event` until n8n handles them. The webhook receives the
event ID in `Idempotency-Key` and the shared secret in
`X-HuellaMap-Webhook-Secret`; neither is logged. The n8n installation must store/deduplicate that
idempotency key before adding any non-idempotent downstream effects.

[`n8n/huellamap-report-webhook.json`](./n8n/huellamap-report-webhook.json) is a versioned,
inactive workflow with a Header Auth webhook and a 202 acknowledgement. Before activation, import
it in the private n8n instance, create an n8n Header Auth credential with the exact header name,
bind it to the webhook node, and provide the matching secret from
The n8n editor and webhook must be private; any non-loopback `N8N_WEBHOOK_URL` must use HTTPS.
QA and Production deployment remain deferred; no n8n SSM secret bundle or security-group rule is
created by the Reports provisioning script.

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
