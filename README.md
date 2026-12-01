# HuellaMap

HuellaMap is an academic platform for reporting, finding, and managing lost,
sighted, found, and adoptable pets in Pichincha, Ecuador. The current delivery
includes a Spanish-language web client, Keycloak-based identity, and a
Spring Boot Reports API.

## Current delivery

- **Web frontend:** Responsive React and TypeScript single-page application
  for public reports, details, registration/login, image suggestions, and
  authenticated report management.
- **Identity Service:** Official Keycloak distribution with the `huellamap`
  realm. It provides registration, login, password reset, OIDC, JWTs, refresh,
  logout, and realm roles. No separate Identity API is used.
- **Reports Service:** Java 21 and Spring Boot API for `LOST`, `SIGHTED`,
  `FOUND`, and `ADOPTION` reports, ownership, private image storage, and
  optional Groq-powered image analysis.
- **Persistent data:** PostgreSQL with PostGIS, single-node Kafka in KRaft
  mode, and Elasticsearch are hosted on a dedicated EC2 data instance with
  encrypted persistent EBS storage. Elasticsearch is infrastructure for
  future search work; a Search Service is not part of the current delivery.
- **Automation:** Reports events use a PostgreSQL transactional outbox.
  n8n integration is prepared but disabled by default; new events remain
  durable in PostgreSQL until automation is deliberately enabled.
- **Deployment:** Terraform-managed QA and Production environments, private
  ECR repositories, static frontend releases in S3, and GitHub Actions
  deployment workflows.

Android APK and Windows EXE packaging, a dedicated Search Service, and
production activation of n8n are deferred.

## Architecture

```text
React / TypeScript web client
       | OIDC Authorization Code + PKCE
       v
     Keycloak --------------------------+
       |                                 |
       | JWT                             |
       v                                 v
 Reports Service ----------------> PostgreSQL / PostGIS
       |                                  |
       +---- private images -> S3         +---- transactional outbox
       |                                              |
       +---------------- Kafka <---------------------+

Nginx on the application EC2 instance routes /auth and /api/reports and serves
the static frontend. Application instances run in an Auto Scaling Group;
stateful data services run separately on the persistent data instance.
```

The Reports Service validates JWT signature, issuer, expiration, audience, and
realm roles. The token subject (`sub`) is the stable report-owner identifier.
Image analysis is optional, requires an authenticated user, and returns
suggestions for human review; manual report creation does not depend on Groq.

## Technology

| Area | Technologies |
| --- | --- |
| Frontend | React, TypeScript, Vite, `oidc-client-ts` |
| Identity | Keycloak 26.8.2, OpenID Connect, PKCE S256 |
| Backend | Java 21, Spring Boot 3.5, Spring Security, Maven |
| Data | PostgreSQL, PostGIS, Apache Kafka (KRaft), Elasticsearch |
| Images and AI | Private Amazon S3, optional Groq Vision API |
| Infrastructure | Terraform, Docker, Docker Compose, AWS EC2, EBS, ALB, ECR, SSM |
| CI/CD | GitHub Actions, immutable image digests, release manifests |
| Automated checks | Unit, Functional, Load, and authenticated API E2E gates |

## Local development

Requirements: Docker with the Linux engine, Node.js/npm, Java 21, Maven, and
Python 3. The Compose stack uses disposable local credentials; never reuse
them in QA or Production.

From the repository root in PowerShell:

```powershell
if (-not (Test-Path services/reports-service/.env)) {
  Copy-Item services/reports-service/.env.example services/reports-service/.env
}
docker compose --env-file services/reports-service/.env -f services/reports-service/compose.yaml up --build -d

if (-not (Test-Path frontend/.env.local)) {
  Copy-Item frontend/.env.example frontend/.env.local
}
Push-Location frontend
npm ci
npm run dev
Pop-Location
```

Open `http://localhost:5173`. Local Keycloak is available at
`http://localhost:8180/auth/`; the web client uses the local HuellaMap realm.
Groq analysis is off unless a local key is configured. n8n is not started by
default; the Compose `automation` profile requires an explicit encryption key.

Stop the local stack without deleting its volumes:

```powershell
docker compose --env-file services/reports-service/.env -f services/reports-service/compose.yaml down
```

## Tests

Run the Reports Service unit and integration suite:

```powershell
mvn -B -f services/reports-service/pom.xml verify
```

Run the Keycloak realm and real authentication integration checks:

```powershell
python tests/identity/test_realm_config.py
bash tests/identity/run-integration.sh
```

Run the frontend checks and production build:

```powershell
Push-Location frontend
npm ci
npm run typecheck
npm test
npm run build
Pop-Location
```

The Deploy QA workflow runs Unit and Functional gates before deployment, then
Load and authenticated API E2E gates against QA. A QA release is activated
only after all four gates pass. The authenticated E2E workflow verifies the
direct ALB origin TLS certificate before using test credentials; Cloudflare
edge HTTPS alone is not sufficient. Production promotion requires the
successful QA workflow run and release manifest for the exact approved commit.

## Environments and delivery

- QA: `https://matiasfernandezqa1.distribuidauce.org`
- Terraform operations use [`infrastructure/terraform/deploy.ps1`](infrastructure/terraform/deploy.ps1),
  which checks the selected AWS account and applies only a saved, environment-specific
  plan. See the [Terraform guide](infrastructure/terraform/README.md).
- Identity configuration and local startup are documented in
  [`services/identity-service/README.md`](services/identity-service/README.md).
- Reports API, local Compose, QA secrets, and data requirements are documented in
  [`services/reports-service/README.md`](services/reports-service/README.md).
- QA routing and service URLs are described in [`docs/qa-reverse-proxy.md`](docs/qa-reverse-proxy.md).
- Production approval and quality-gate requirements are in
  [`docs/github-settings-production-gate.md`](docs/github-settings-production-gate.md).

The branch flow is `feature/HM-XX-task-description` → `dev` → `qa` → `prod`.
Feature work is reviewed into `dev`; `dev` is promoted to QA by pull request.
Production promotion requires an approved `qa` → `prod` pull request. Direct
pushes to protected branches are prohibited.

Do not commit passwords, API keys, AWS credentials, local `.env` files, or
Terraform state. Environment secrets are provisioned outside Git and supplied
to deployments through AWS Systems Manager Parameter Store SecureString and
GitHub environment secrets.
