# HuellaMap n8n automation

This directory is the canonical location for the versioned HuellaMap n8n workflow. The local
automation stack reuses the root Compose `automation` profile, the Reports Service transactional
outbox, and the existing Kafka topic. It does not add a microservice, a managed n8n service, or an
external notification provider.

## Files

| File | Purpose |
|---|---|
| `huellamap-report-webhook.json` | Sanitized, inactive workflow export. Imports the production webhook `/webhook/huellamap-report`. |
| `import-workflow.mjs` | Reproducible credential and workflow import plus activation through the running n8n container. |
| `validate-workflow.mjs` | Offline contract/security validation of the exported JSON. |
| `test-workflow.mjs` | Real HTTP test against a running automation stack: all report branches, update, duplicate delivery, closure, and deduplication across container recreation. |
| `project.json` | Nx targets: `validate`, `serve`, `import`, `test`, `logs`. |

## Event contract

Reports writes `ReportCreated`, `ReportUpdated`, and `ReportClosed` rows to `outbox_event` in the
same PostgreSQL transaction as the report mutation. When automation is enabled, `OutboxPublisher`
publishes a `ReportEventEnvelope` to Kafka. `ReportEventConsumer` forwards a sanitized envelope to
the n8n production webhook using:

- `X-HuellaMap-Webhook-Secret`: shared secret between Reports and the n8n Header Auth credential.
- `Idempotency-Key`: the stable `eventId` UUID.

Only these payload fields are forwarded: `reportId`, `type`, `species`, `reason`, `status`,
`closureReason`. The envelope also carries `eventId`, `aggregateId`, `eventType`, and `occurredAt`.
Photographs, object keys, signed URLs, access tokens, descriptions, contact data, and precise
private coordinates are never sent.

The workflow branches on `eventType`: `ReportClosed` produces a Spanish closure message from the
closure reason, `ReportUpdated` produces a Spanish update message, and other events branch on
report `type` (`LOST`, `FOUND`, `SIGHTED`, `ADOPTION`). Each branch writes a Spanish summary. An
unknown report type falls back to a generic manual-review message instead of failing the webhook.
Every execution is retained in the n8n editor for inspection.

## Reliable processing

- Report creation never calls n8n. The outbox row is committed with the report.
- `ReportEventConsumer` retries a failing webhook a bounded number of times
  (`N8N_MAX_ATTEMPTS`, default 5) with a short delay (`N8N_RETRY_DELAY_MS`, default 2000 ms).
- After exhaustion, the full Kafka message, event ID, event type, attempt count, and last error are
  stored in PostgreSQL `failed_event` (Flyway V6). The Kafka offset is committed so the partition is
  not blocked forever.
- `FailedEventRecovery` runs only when the consumer is enabled and retries stored events with a
  capped exponential backoff (`N8N_FAILED_EVENT_RETRY_MS`, `N8N_FAILED_EVENT_MAX_BACKOFF_MS`,
  `N8N_RECOVERY_DELAY_MS`). Recovery is durable across restarts.
- Malformed messages are stored in `failed_event` without a retry schedule for manual inspection,
  so they cannot poison the topic or disappear silently.
- If the Reports database is unavailable after a successful webhook call, the listener does not
  commit the Kafka offset and the broker redelivers the event. n8n deduplicates by `eventId`.
- This is **at-least-once delivery with idempotent automation effects**. Exactly-once delivery is
  not claimed.
- Verified locally: with n8n stopped, report creation/update/closure still succeeded at the API,
  the events were stored in `failed_event`, and they were delivered to n8n after recovery once the
  container was started again.

Idempotency has two layers:

1. Reports records processed event IDs in `processed_event` and skips already processed events.
2. n8n keeps a small JSON state file at
   `/home/node/.n8n/huellamap-automation-state.json` inside the persistent `n8n-data` volume. The
   workflow returns the original Spanish summary for a repeated `eventId` and does not repeat the
   branch effect. The file is bounded to the most recent 1000 events. This is a best-effort
   single-instance deduplication layer, not a distributed exactly-once guarantee.

## Local startup

Use disposable values only. Never commit the resulting `.env`.

1. Generate local secrets in the ignored root `.env`:

   ```powershell
   # PowerShell: generate values without printing them into shell history files.
   $env:N8N_ENCRYPTION_KEY = [Convert]::ToBase64String((1..48 | ForEach-Object { Get-Random -Maximum 256 }))
   $env:LOCAL_N8N_WEBHOOK_SECRET = [Convert]::ToBase64String((1..48 | ForEach-Object { Get-Random -Maximum 256 }))
   ```

   Add these names to `.env` with your chosen values:
   `N8N_ENCRYPTION_KEY`, `LOCAL_N8N_WEBHOOK_SECRET`, `LOCAL_N8N_ENABLED=true`.

2. Start the optional automation stack:

   ```powershell
   docker compose --profile automation up -d n8n
   docker compose up -d --no-deps reports-service
   ```

3. Open the editor at <http://127.0.0.1:5680>. Create the native n8n owner account on first launch
   (email and password are stored in the n8n volume; they are never committed). The editor and
   webhook port are bound only to loopback.

4. Import and activate the workflow and the Header Auth credential:

   ```powershell
   node automation/n8n/import-workflow.mjs
   ```

   The script reads `LOCAL_N8N_WEBHOOK_SECRET` or `N8N_WEBHOOK_SECRET`, starts `n8n` if needed,
   imports the credential with the fixed ID `huellamap-webhook-secret`, imports the workflow with
   the fixed ID `huellamap-report-automation`, activates it, and restarts n8n. The secret is written
   only to a temporary file that is copied into the container and removed; it is never printed.

5. Verify the real workflow:

   ```powershell
   node automation/n8n/test-workflow.mjs
   ```

6. To disable automation again, set `LOCAL_N8N_ENABLED=false` and recreate Reports:
   `docker compose up -d --no-deps reports-service`. Stop n8n with
   `docker compose --profile automation stop n8n`. Volumes are preserved.

Manual UI import is also supported: import the JSON, open the workflow, bind the webhook node to a
Header Auth credential named `HuellaMap Webhook Secret` with header name
`X-HuellaMap-Webhook-Secret`, then activate the workflow. Use the production URL
`http://n8n:5678/webhook/huellamap-report` internally; never use the editor test webhook.

## Security configuration

- Native n8n user management and editor authentication stay enabled. Do not set
  `N8N_USER_MANAGEMENT_DISABLED`.
- `N8N_ENCRYPTION_KEY` is required and is validated before the container starts. Back it up with the
  protected `n8n-data` volume; changing it invalidates stored credentials.
- The webhook uses the `X-HuellaMap-Webhook-Secret` Header Auth credential. Unauthenticated requests
  receive HTTP 403. The secret is never placed in the URL.
- Reports rejects an enabled plain-HTTP webhook unless the URL is loopback or the explicit
  `N8N_ALLOW_INSECURE_INTERNAL=true` opt-in is set for the isolated Compose network. Outside local
  development, use HTTPS.
- `NODE_FUNCTION_ALLOW_BUILTIN=fs` is limited to the local, vetted workflow that maintains the
  deduplication state file. Do not allow arbitrary built-ins on a shared or public n8n instance.
- Diagnostics, personalization, templates, version notifications, and the hiring banner are
  disabled. Execution pruning keeps 168 hours (`EXECUTIONS_DATA_MAX_AGE`) while saving executions
  for editor inspection.
- The editor host port is fixed at `127.0.0.1:5680:5678`; it is never published on a public
  interface.
- No email, Telegram, WhatsApp, or social-media provider is configured.

## Environment variable names

Local root stack:

- `N8N_ENCRYPTION_KEY`
- `LOCAL_N8N_ENABLED`
- `LOCAL_N8N_WEBHOOK_URL`
- `LOCAL_N8N_WEBHOOK_SECRET`
- `LOCAL_N8N_MAX_ATTEMPTS`
- `LOCAL_N8N_RETRY_DELAY_MS`
- `LOCAL_N8N_FAILED_EVENT_RETRY_MS`
- `LOCAL_N8N_FAILED_EVENT_MAX_BACKOFF_MS`
- `LOCAL_N8N_RECOVERY_DELAY_MS`
- `LOCAL_N8N_PORT` (test scripts only; Compose currently fixes 5680)

Reports Service:

- `N8N_ENABLED`
- `N8N_WEBHOOK_URL`
- `N8N_WEBHOOK_SECRET`
- `N8N_ALLOW_INSECURE_INTERNAL`
- `N8N_MAX_ATTEMPTS`
- `N8N_RETRY_DELAY_MS`
- `N8N_FAILED_EVENT_RETRY_MS`
- `N8N_FAILED_EVENT_MAX_BACKOFF_MS`
- `N8N_RECOVERY_DELAY_MS`

Standalone Reports Compose uses the same names and `n8n` as the internal host.

## Verification commands

```powershell
node automation/n8n/validate-workflow.mjs
npx.cmd nx run automation-n8n:validate
npx.cmd nx run automation-n8n:import
npx.cmd nx run automation-n8n:test
mvn -B -f services/reports-service/pom.xml verify
```

The real workflow test is distinct from the mocked `N8nWebhookClientTest` and
`ReportEventConsumerTest` unit tests: it sends authenticated HTTP requests to the running n8n
container and inspects the persisted deduplication state.

## Production

QA/PROD deployment is intentionally out of scope for HM-34. See
[`docs/n8n-aws-deployment.md`](../../docs/n8n-aws-deployment.md) for the proposed private deployment
and administrative access design.
