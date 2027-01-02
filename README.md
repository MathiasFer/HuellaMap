# HuellaMap

HuellaMap is an academic platform for reporting lost, sighted, found and adoptable pets in Pichincha, Ecuador. Residents publish reports with photos and locations. Anyone can search published reports by text, filters and distance. Signed-in accounts get aggregated, privacy-preserving statistics.

## Features

- **Reports**: create, edit and close reports with photos, location and pet attributes. Ownership rules apply, and administrators can moderate.
- **AI-assisted reports**: optional photo analysis with Groq suggests species, colors and other fields. It is off unless an API key is configured.
- **Search**: full-text search with filters, distance and radius, and sorting, backed by Elasticsearch.
- **Map**: public exploration of active reports by visible area, with clusters, a heatmap and the areas with most reports. Deployed in QA during session 2B. Post-reconstruction route acceptance is tracked separately.
- **Analytics**: daily, weekly and monthly indicators for every signed-in account. Groups with fewer than five reports are suppressed.
- **Automation**: n8n workflows react to report events, for example notifications.
- **Clients**: a React web application plus Android and desktop packages in `apps/`.

## Architecture

| Component | Technology | Responsibility |
| --- | --- | --- |
| `frontend/` | React, TypeScript, Vite; served by Nginx in containers | Web client, OIDC Authorization Code with PKCE |
| `services/identity-service/` | Keycloak 26, PostgreSQL | `huellamap` realm, users and roles (`USER`, `ORGANIZATION`, `ADMIN`) |
| `services/reports-service/` | Java 21, Spring Boot, PostgreSQL + PostGIS, Flyway | Source of truth for reports and S3 image references, transactional outbox |
| `services/search-service/` | Java 21, Spring Boot, PostgreSQL, Elasticsearch 8 | Owns the indexing ledger and operations in PostgreSQL and the rebuildable search index in Elasticsearch |
| `services/analytics-service/` | Java 21, Spring Boot, PostgreSQL | Analytics projection with k-anonymity (k = 5) |
| `services/map-service/` | Java 21, Spring Boot, PostgreSQL + PostGIS | Geographic projection for the map: clusters, heatmap and areas |
| `services/scraper-service/` | Python, PostgreSQL, S3 | External posts, private image references and transactional collection outbox |
| `services/enrichment-service/` | Python, MongoDB | Classification and structured extraction for external posts |
| `services/deduplication-service/` | Python, Supabase PostgreSQL with pgvector | Hybrid duplicate assessment and semantic index |
| `services/organization-service/` | Java 21, Spring Boot, PostgreSQL | Organization membership, invitations, batch jobs and exports |
| `automation/n8n/` | n8n | Workflows triggered by report events |
| `contracts/` | OpenAPI and event schemas | API and event contracts |

Protected APIs validate the configured Keycloak issuer, service audience and applicable roles. Reports keeps photos in private S3-compatible storage. In AWS, a storage broker with mutual TLS serves them. Services follow a [hexagonal architecture](docs/hexagonal-architecture.md).

### Event-driven communication

Reports writes domain events (`ReportCreated`, `ReportUpdated`, `ReportClosed`) to a transactional outbox in its database and publishes them to the Kafka topic `reports.events`. Search, Analytics and Map consume the topic independently and track processed events or report versions, so redelivery is idempotent.

A Reports adapter forwards events to an n8n webhook. Recovery `ReportSnapshot` events rebuild the projections and are never sent to n8n. Administrators can republish existing reports through an internal backfill API that is not exposed publicly. Each event switch (consumers, outbox, backfill, n8n) is independent. See [event recovery](docs/hm-42-event-recovery.md) and the [n8n runbook](docs/n8n-automation-runbook.md).

### External publications and organization batches

RabbitMQ carries the external collection, enrichment and assessment stages. Messages refer to private image objects rather than embedding image bytes. Reports makes the final publication decision, applies exceptional ADMIN moderation and emits the resulting native report events on Kafka. Deduplication also consumes native report events for matching. Organization batch workers call Reports with a dedicated service identity and a stable idempotency key for each row. See [external publications](docs/external-reports.md), [messaging and dead-letter recovery](docs/hm-59-hm-60-messaging-handoff.md) and [Organization](docs/organization-service.md).

## AWS infrastructure

Terraform defines the target platform in `infrastructure/terraform/stacks/clean-platform`, with the persistent resources of QA in `clean-persistent` and reusable modules in `infrastructure/terraform/modules`:

- VPC with public and private subnets, a public Application Load Balancer with ACM certificates, and an HTTP API with a JWT authorizer in front of an internal load balancer.
- ECS Fargate runs the web frontend and nine microservices. Scraper collection runs on demand. Amazon ECR holds the immutable images.
- Amazon RDS hosts separate application databases. The private data host runs Kafka (mutual TLS), Elasticsearch, RabbitMQ, MongoDB, MQTT and n8n. Supabase hosts the Deduplication database and pgvector index.
- A highly available storage broker (two EC2 instances behind a Network Load Balancer) for private S3 photo access.
- Secrets in SSM Parameter Store as SecureString. They are referenced by ARN and never stored in Git or Terraform inputs.

`scripts/clean_account.py` bootstraps an empty account in reviewed stages, restores preserved data and switches event features on or off. See [ephemeral QA](docs/ephemeral-qa.md), [account replacement](docs/account-replacement.md), [clean QA rebuild](docs/qa-clean-rebuild.md), the [Terraform guide](infrastructure/terraform/README.md) and the [architecture decision records](docs/adr/).

See the [nine-service deployment and data ownership diagrams](docs/qa-nine-service-architecture.md) for the runtime topology, event paths and backup boundaries.

### Operational runbooks

| Operation | Existing runbook |
| --- | --- |
| QA start, shutdown and protected recovery | [Ephemeral QA](docs/ephemeral-qa.md) |
| Restore validation, integrity checks and recovery evidence | [Reconstruction validation](docs/hm-57-reconstruction-validation.md) |
| Public certificate renewal and recovery | [Certificate operations](docs/hm-45-domain-certificate-operations.md) |
| Private PostgreSQL access without inbound SSH | [SSM database access](docs/hm-56-private-database-access.md) |
| RabbitMQ dead-letter handling | [RabbitMQ operations](infrastructure/rabbitmq/README.md#operations) |
| Kafka replay and projection recovery | [Event recovery](docs/hm-42-event-recovery.md) |

Reviewer, date and result of each one: [runbook reviews](docs/runbook-reviews.md). Decisions: [docs/adr](docs/adr). What is left to accept the project, with its commands: [final acceptance](docs/final-acceptance.md).

## CI/CD and branch strategy

Changes flow `dev` → `qa` → `prod` through pull requests. `scripts/branch-policy.sh` enforces branch names and titles:

| Source branch | Target | Pull request title |
| --- | --- | --- |
| `feature/HM-<n>-slug`, `fix\|docs\|maintenance/HM-<n>-slug` | `dev` | `HM-<n>: description` |
| `fix\|docs\|maintenance/slug` | `dev` | `type(scope): description` |
| `dev` | `qa` | `HM-<n>: description` |
| `qa` or an authorized `release/prod-<NN>-slug` | `prod` | `PROD <NN>: description` |

Workflows in `.github/workflows/`:

- **CI**: change detection, script syntax, shell tests, Compose validation, n8n workflow validation, event contracts, image builds, frontend checks and secret scanning.
- **QA Candidate**: on every `dev` → `qa` pull request, builds the release candidate once and runs the **four required test categories** against those exact artifacts:
  - Unit Tests
  - Functional Tests
  - Load Tests
  - End-to-End Tests
- **Terraform**: format, validation and tests for stacks and modules on pull requests, plus a manually dispatched plan or apply.
- **Production Promotion Gates**: checks that PROD receives exactly the release validated in QA.
- **Native packages**: QA builds of the Android APK and the Windows installer.

Details: [clean platform delivery](docs/clean-platform-delivery.md), [selective delivery](docs/hm-37-selective-delivery.md) and [production approval rules](docs/github-settings-production-gate.md).

## Local development

Requirements: Docker Desktop with Compose v2.24.4 or later, Node.js 22.12 or later, and Java 21 to run the services outside containers. On Windows, use WSL for the Bash test suites.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d --build
docker compose ps
```

| Service | Default local URL |
| --- | --- |
| Web (Vite with hot reload) | http://localhost:5173 |
| Keycloak | http://127.0.0.1:8181/auth/ |
| Reports API | http://localhost:8282/api/reports |

The root Compose file starts the web client, Keycloak, Reports, PostgreSQL, Kafka and S3-compatible storage. Optional profiles add the map (`--profile map`, see [Map](docs/map-service.md)), Elasticsearch (`--profile search`) and n8n (`--profile automation`). Search and Analytics can be run from their own directories (see [Search](docs/search-service.md) and [Analytics](docs/analytics-service.md)). `.env.example` holds disposable local values only. Groq stays off unless `LOCAL_GROQ_ENABLED=true` and a local key are set in your `.env`.

Nx orchestrates the existing tools in this monorepo:

```powershell
npm ci; npm ci --prefix frontend
npm exec -- nx show projects
npm exec -- nx run-many -t test -p identity-service reports-service frontend
npm exec -- nx affected -t lint --base=origin/dev
```

More commands: [Identity](services/identity-service/README.md) and [Reports](services/reports-service/README.md).

## Delivery status

| Capability | QA | PROD |
| --- | --- | --- |
| Clean platform bootstrap with Terraform, web plus nine microservices | Rebuilt in session 2B; [two consecutive timed cycles](docs/final-acceptance.md#attempts-of-2027-01-01) on 2027-01-01, rollback pending | Pending clean account bootstrap |
| Login and navigation | Validated | Pending |
| Report creation with photos | Working after the storage broker fix; full manual validation pending | Pending |
| Search: text, filters, sorting, distance and radius | Validated with synthetic demo data | Pending |
| Analytics with k = 5 suppression | Data validated; dashboard access requires signing in | Pending |
| Kafka events, consumers, outbox and administrative backfill | Validated: lag 0, no duplicates | Pending |
| Groq photo analysis | Enabled; validation with a real photo pending | Pending |
| n8n automation | Enabled; actions with a fresh event pending | Pending |
| Automated QA deployment and promotion to PROD | Session 2B sealed after protected delivery and live gates; repeated selective deploy and rollback evidence pending | Pending |
| Autoscaling | Not enabled by design. Services scale independently by desired count | Pending |

The QA demo seed is synthetic and must not be used for real metrics. See [QA demo seed](docs/qa-demo-seed.md) and [incremental PROD delivery](docs/incremental-prod-delivery.md).

## Security

Never commit credentials, tokens or environment-specific secrets. Local values live in `.env`, which Git ignores. Cloud secrets live in SSM Parameter Store and GitHub Environments. See the [secrets inventory](docs/secrets-inventory.md).

OpenAPI contracts and the local Swagger UI are documented in [the API reference](docs/hm-62-api-reference.md). The Postman collection and its checks are in [tests/api-smoke](tests/api-smoke/README.md).
