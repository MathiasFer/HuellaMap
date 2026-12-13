# ADR 0008: n8n Automation Integration

- Status: Accepted (integration implemented; QA/Production deployment deferred)
- Date: 2026-11-30
- Ticket: HM-22
- Related: ADR 0005 (compute tier), ADR 0006 (persistent data),
  ADR 0007 (automated CI/CD pipelines)

## Context

HuellaMap needs lightweight business-process automation (notifications,
scheduled jobs, cross-system glue) without adding a new managed service to the
AWS Academy accounts (no new IAM roles, no new AWS billable services). n8n is
the chosen self-hosted automation tool. HM-22 may only **prepare** the
decision: no n8n instance is deployed, no security-group rule is opened, and
no database is created in this ticket.

Placement constraints:

1. Application instances are ephemeral (Auto Scaling group, replaced on
   scale/refresh) and must not host stateful services.
2. The persistent data EC2 instance already runs a bounded memory budget.
3. AWS Academy IAM boundaries forbid new roles; anything we run must fit the
   existing `LabRole`/`voclabs` permissions.
4. Security-group changes to the data instance are out of scope for HM-22.

## Decision

1. **Placement: the persistent data EC2 instance, never the ASG.**
   n8n runs as a Docker container on the existing persistent data host
   (`t3.large`, 2 vCPU / 8 GiB) alongside Elasticsearch, Kafka and
   PostgreSQL, because it needs durable storage for workflow state and
   credentials. Application ASG instances stay stateless and run only the
   application Compose project.

2. **Memory budget (fits with headroom).**

   | Consumer | Reservation |
   | --- | --- |
   | Elasticsearch | 3072 MiB |
   | Kafka | 1536 MiB |
   | PostgreSQL | 1024 MiB |
   | **Subtotal** | **5632 MiB** |
   | Remaining on 8 GiB | ~2560 MiB |
   | n8n (planned) | 512-768 MiB |

   n8n therefore does not require a instance-type change.

3. **Image: pinned digest, not a floating tag.** Implementation must pin
   `n8nio/n8n@sha256:<digest>` (digest captured at implementation time and
   recorded here or in the deployment manifest) so rebuilds are reproducible
   and no implicit upgrades happen.

4. **Secrets: SSM SecureString.** The n8n encryption key lives at
   `/huellamap/<env>/automation/n8n-encryption-key` (SecureString, standard
   AWS KMS key). Container environment reads it at start via SSM; the value is
   never printed, never committed, and never passed through process argv.

5. **Database: deferred.** A dedicated `huellamap_n8n` PostgreSQL database is
   **not** created in HM-22. Initial implementation may run n8n with its
   default embedded SQLite on the data volume as a bootstrap, with the
   PostgreSQL migration tracked as follow-up work once the data-plane ticket
   allows schema creation.

6. **Connectivity: deferred security-group rule.** n8n's editor/webhook port
   `5678` must not be opened in HM-22 (infrastructure changes outside the
   ticket scope). Until the rule exists, n8n is reachable only from inside the
   data instance itself (localhost), which is sufficient for configuration via
   SSH tunnel and for testing.

7. **Integration style: durable outbox and Kafka delivery.** Report mutations
   write events to PostgreSQL's outbox in the same transaction. With
   `N8N_ENABLED=false` (the default), the publisher and consumer are both
   stopped, leaving new events durable in the outbox. When explicitly enabled,
   the publisher drains the outbox to Kafka and the consumer retries the
   internal HTTPS webhook until success. Each delivery carries an idempotency
   key; `processed_event` is updated only after the webhook succeeds.

8. **Never inside the deploy critical path.** CI/CD workflows (HM-22) do not
   call n8n; automation is an asynchronous consumer of events, so an n8n outage
   cannot block builds, promotions, or instance bootstrap.

## Consequences

- The local Compose configuration exposes n8n only through the explicit
  `automation` profile on loopback and requires a configured encryption key.
  The QA provisioning script does not create n8n secrets or enable the event
  consumer; QA/Production deployment and network access remain deferred.
- Before enabling n8n outside local development, pin the production image by
  digest, provision the SecureString, establish a private HTTPS endpoint,
  verify the instance-role permissions and memory headroom, and define the
  encrypted credential backup/rotation procedure.
- Sizing headroom (~1.8 GiB after n8n) remains available, but adding more
  stateful services to the data instance requires re-checking this budget.
- Because n8n holds workflow credentials, its encryption key rotation and
  backup story must be defined before production use (out of scope here).

## Addendum (HM-43, 2026-12-12)

- Decision 5 is resolved for local development: n8n stores its state in a dedicated PostgreSQL
  database (`n8n-db`), which also holds the `automation` schema used for durable deduplication.
  QA and Production still run the HM-36 SQLite deployment until HM-37 provisions the database.
- Decision 7 is refined: one inline delivery per Kafka record, a durable retry schedule in
  `failed_event`, at most 5 counted attempts with doubling delays and an explicit dead letter.
  n8n unavailability does not consume attempts.
- Webhook authentication moves from a static header to a short-lived HS256 token verified natively
  by n8n and bound to the event and body. See `docs/n8n-automation-runbook.md`.
