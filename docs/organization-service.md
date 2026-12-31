# HM-71 Organization Service

Approved organizations publish reports in bulk, export public reports and receive a signed message when the work finishes.

| Question | Owner |
| --- | --- |
| Who is this account, and does it have the `ORGANIZATION` role? | Keycloak |
| Which organization is it, is it approved, and who belongs to it? | **Organization Service** |
| Who owns a report, and is it published? | Reports |
| Which public reports match a filter? | Search |

The service keeps no names, emails, passwords or roles of people. A member is only the UUID of the account.

## Access

Every operation of an organization needs three things, read on each request:

1. The `ORGANIZATION` role in the token. A Keycloak administrator assigns it by hand; the service cannot.
2. Membership of that organization.
3. The organization is approved.

An administrator is not a member, so the `ADMIN` role alone cannot act for an organization. An organization of others and one that does not
exist give the same answer. Suspending an organization or removing a member takes effect on the next request, and also stops a batch between
two rows. Removing the role in Keycloak takes effect when the token expires (5 minutes).

**Joining.** An account applies and becomes the owner of a pending organization. An `ADMIN` approves or rejects it, and later can suspend it;
each decision keeps who, when and why. Owners invite with a code that works once, for 7 days; only its hash is stored.

## API

Base `/api/organizations`. OpenAPI: `/v3/api-docs`. Errors are problem details with a `code`.

| Route | Who |
| --- | --- |
| `POST /`, `GET /mine`, `POST /invitations/accept` | Any account |
| `GET /{id}`, `GET /{id}/members` | Members and `ADMIN` |
| `PUT /{id}`, `DELETE /{id}/members/{account}` | Owners; a member can also leave |
| `PUT /{id}/members/{account}`, `POST /{id}/invitations`, `PUT /{id}/webhook` | Owners, with the three conditions |
| `/{id}/batches`, `/{id}/exports`, `/{id}/quota` | Members, with the three conditions |
| `GET /admin?status=`, `PUT /admin/{id}/status` | `ADMIN` |

## Reports in bulk

`PUT /{id}/batches/{batchId}` with a CSV in `file` (UTF-8, comma or semicolon, up to 500 rows and 2 MB). The client chooses `batchId`.

- Required columns: `type`, `species`, `sex`, `size`, `ageRange`, `colors` (separated by `|`), `description`. Optional: `breed`, `locality`,
  `latitude`, `longitude`, `locationAccuracyMeters`, `validUntil` (last day). **Any other column is refused**, because it could hold contact data.
- `GET …/{batchId}` shows the progress and `…/rows?status=REJECTED` the wrong rows, with field and code and never the text.
- The account that uploads the file owns the reports. The organization travels with each of them.
- **Nothing repeats.** The same `batchId` with the same file returns the same batch, and with another file gives 409. The same file under
  another `batchId` also gives 409. Every row has a permanent key, and Reports must return the same report for the same key.
- A batch that ends as `FAILED` or `CANCELLED` continues when it is sent again.

**Off by default (`BATCH_INGESTION_ENABLED=false`, answer 503).** The client in `HttpReports` uses the operation of HM-81:
`POST /api/reports/organization-reports` with `Idempotency-Key`, `publisherId`, `organizationId` and `report`. The service never uses the current `POST /api/reports`, because repeating it creates another report.

The work goes through RabbitMQ (`contracts/events/organization`, draft). The names of the queues are configuration and belong to HM-53.

## Exports

`POST /{id}/exports` with `types`, `species`, `locality`, `publishedFrom` and `publishedTo` (days of Ecuador). Then `…/items` gives JSON pages
and `…/file` a CSV.

- The source is the public Search API, so an export only has reports that are public and active when it is made. There is no other copy.
- Approved fields: id, type, species, sex, size, age range, breed, colours, locality, approximate coordinates, dates and link.
  Never description, photos, publisher or organization. Short texts that seem to hold a phone, an email or a link are left empty.
- Search answers up to 10,000 reports. `truncated` says that there were more: choose a shorter period.
- Reports that change while the export is made may be missing from it.
- Cells that a spreadsheet would run as a formula start with an apostrophe.

Daily limits for each organization: 20 batches, 1,000 valid rows and 20 exports. Beyond them, 429 with `Retry-After`. Uploaded files and
exports are deleted 7 days after they finish.

## Webhooks

`PUT /{id}/webhook` saves an HTTPS address and returns a secret that is not shown again. Saving again changes the secret.

`batch.finished` and `export.finished` send identifiers and totals. A failed delivery is retried up to 8 times with the same `X-HuellaMap-Delivery`.
To verify `X-HuellaMap-Signature: t=<seconds>,v1=<hex>`:

1. Calculate HMAC-SHA256 of `<t>.<body as received>` with the secret, and compare it with `v1` in constant time.
2. Refuse a `t` older than a few minutes, and ignore a delivery that was already received.

The client only connects to public addresses, checks the same IP to which it connects, does not follow redirects and does not read the answer.

## Configuration

| Variable | Purpose |
| --- | --- |
| `ORGANIZATION_DB_URL`, `ORGANIZATION_DB_USER`, `ORGANIZATION_DB_PASSWORD` | Own PostgreSQL database |
| `RABBITMQ_URL`, `BATCH_EXCHANGE`, `BATCH_ROUTING_KEY`, `BATCH_QUEUE` | Broker |
| `ORGANIZATION_S3_BUCKET`, `ORGANIZATION_S3_ENDPOINT`, `AWS_REGION` | Private bucket |
| `SEARCH_API_URL`, `PUBLIC_WEB_URL` | Source of the exports and link of each report |
| `BATCH_INGESTION_ENABLED`, `REPORTS_API_URL`, `SERVICE_TOKEN_URL`, `SERVICE_CLIENT_ID`, `SERVICE_CLIENT_SECRET` | Reports in bulk |
| `WEBHOOK_MASTER_KEY` | Base64 of 32 random bytes. Without it there are no webhooks. Changing it changes every secret |
| `QUOTA_BATCHES_PER_DAY`, `QUOTA_ROWS_PER_DAY`, `QUOTA_EXPORTS_PER_DAY` | Daily limits |
| `OIDC_ISSUER_URI`, `OIDC_JWKS_URI`, `OIDC_AUDIENCES` | Keycloak. The audience is `organization-service` |

## Run and test

```sh
docker compose -f services/organization-service/compose.yaml up -d --build --wait   # http://127.0.0.1:8487
node services/organization-service/scripts/maven.mjs test                           # unit and integration, needs Docker
```

## Pending

- [x] Reports: idempotent operation with organization attribution (HM-81). Batches stay off until Keycloak has the service account.
- [ ] Keycloak: optional scope with the audience `organization-service`, and the service account for Reports. The realm is not changed here.
- [ ] HM-53 and HM-54: final names of the queues and approval of the contract.
- [ ] HM-58: build and tests of this service in CI. HM-68: AWS and gateway.
- [x] HM-73: screens of the organizations and of their approval.
- [x] End to end with the real Reports, Search and Keycloak, on 2026-12-30 in a local stack with synthetic data. The audience, the role and
  the service account were created by hand there. In QA it is still pending.

**Deferred:** API keys (the role is enough for #209, and Identity does not have them), Athena, history of webhook deliveries in the API, and
bulk edition or closure.
