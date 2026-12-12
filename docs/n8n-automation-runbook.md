# n8n automation runbook (HM-43)

Operational procedures for the Reports-to-n8n integration described in
[automation/n8n/README.md](../automation/n8n/README.md). Run database commands from an approved
administrative shell. Never paste tokens, secrets or event payloads into tickets or chat.

## Acknowledgement semantics

| n8n answer | Meaning | Reports adapter |
|---|---|---|
| 202 `accepted` | Notification stored and receipt completed in one transaction, or event excluded (`SNAPSHOT_EXCLUDED`, `STALE`) | Marks `processed_event` |
| 200 `duplicate` | Already completed earlier; stored summary returned | Marks `processed_event` |
| 2xx without `accepted: true` for the same `eventId` | Not an acceptance (n8n answers an empty 200 when a workflow fails early) | TRANSIENT |
| 409 `event_in_progress` | Another execution holds the lease | UNAVAILABLE |
| 404, 502, 503, 504, connection or I/O failure | n8n stopped, starting, not yet registered or unreachable | UNAVAILABLE |
| 500 `action_failed`, other 5xx, 408, 425, 429 | The action failed; the lease was released | TRANSIENT |
| 400, 401, 403, 422 and other 4xx | Invalid event, contract or credentials | PERMANENT |

- UNAVAILABLE never consumes the attempt budget and retries with capped backoff, so an n8n outage
  cannot lose or dead-letter an event.
- TRANSIENT consumes one of `N8N_MAX_ATTEMPTS` (5) deliveries. Retries wait base, 2x, 4x, 8x
  (`N8N_FAILED_EVENT_RETRY_MS`, capped by `N8N_FAILED_EVENT_MAX_BACKOFF_MS`). The fifth failure
  dead-letters the event.
- PERMANENT dead-letters at once. Unparseable Kafka records are dead-lettered as MALFORMED.
- The Kafka listener makes one inline attempt per record, so a failing n8n never blocks the
  partition. The `failed_event` row is the durable retry schedule. If Reports cannot write that row,
  the offset is not committed and Kafka redelivers.
- Exactly one internal notification per event is guaranteed by n8n. Kafka delivery remains
  at-least-once.

## Observe

Reports database (`reports` schema):

```sql
-- Retry schedule and dead letters, without payloads
SELECT last_failure_kind,
       count(*) FILTER (WHERE dead_lettered_at IS NULL) AS scheduled,
       count(*) FILTER (WHERE dead_lettered_at IS NOT NULL) AS dead_lettered,
       min(created_at) AS oldest
  FROM failed_event WHERE resolved_at IS NULL GROUP BY last_failure_kind;

SELECT id, event_id, event_type, attempts, unavailable_retries, last_failure_kind, last_error,
       next_attempt_at, dead_lettered_at
  FROM failed_event WHERE resolved_at IS NULL ORDER BY created_at LIMIT 50;
```

n8n database (`n8n` database, as `n8n_admin`):

```sql
SELECT * FROM automation.event_status;                       -- counts per status and outcome
SELECT event_id, event_type, status, attempts, outcome, last_error, updated_at
  FROM automation.event_receipt WHERE status IN ('PROCESSING', 'FAILED') ORDER BY updated_at;
SELECT * FROM automation.settings;
```

Correlate by `eventId`: it is the outbox row ID, the Kafka envelope ID, the `Idempotency-Key` header,
the token `eventId` claim, the receipt primary key and the value in every adapter log line.

Health: `GET /healthz` (process) and `GET /healthz/readiness` (database connected and migrated) on
the n8n port. Locally the Compose health check uses readiness. Reports exposes its own actuator health.

## Retry a dead letter

1. Find the cause in `last_error` (it contains the HTTP status and the n8n error code, never the payload).
2. Fix it: credentials, contract version, workflow activation or downstream function.
3. Re-schedule only the rows that were fixed. The operation is safe to repeat: n8n deduplicates by
   `eventId` and Reports skips events already in `processed_event`.

```sql
UPDATE failed_event
   SET dead_lettered_at = NULL, attempts = 0, unavailable_retries = 0,
       next_attempt_at = now(), updated_at = now()
 WHERE id = :failed_event_id
   AND resolved_at IS NULL AND dead_lettered_at IS NOT NULL AND event_id IS NOT NULL;
```

4. Within `N8N_RECOVERY_DELAY_MS` the row is resolved or returns to the dead letter with a new cause.
5. Events older than 7 days are answered `STALE` and are not acted on. Replaying them is a business
   decision outside this runbook.

MALFORMED rows have no event identity. Inspect them in a restricted session, then close them with
`UPDATE failed_event SET resolved_at = now(), updated_at = now() WHERE id = :id` and record the
decision. Do not copy their payload outside the database.

## n8n receipts in FAILED or PROCESSING

- FAILED means the action failed and the lease was released. The next Reports retry reclaims it;
  no manual action is needed unless the Reports row is dead-lettered (see above).
- PROCESSING with `lease_until` in the past means an execution was interrupted (crash, restart,
  timeout). The next delivery reclaims it. Never delete a receipt to force reprocessing: deleting a
  COMPLETED receipt can duplicate the effect.

## n8n outage

No action is needed for an outage shorter than the operator's tolerance: events stay in
`failed_event` as UNAVAILABLE and are delivered once n8n answers again. Verify afterwards that
UNAVAILABLE rows drain. If n8n will be down for longer than 7 days, decide before restarting
whether the late events should still produce notifications; by default they are skipped as STALE.

## Replay, backfill and offsets

- `ReportSnapshot` is skipped by the Reports adapter and rejected from routing by the workflow.
  Snapshot backfills never trigger automation.
- Do not reset the `reports-n8n-adapter` group. Its committed offsets and `processed_event` are the
  first deduplication layer. A recovery group for Search or Analytics does not affect n8n.
- If the adapter group is ever replayed, events within 7 days return `duplicate` and older events
  return `STALE`; no notification is repeated.
- During controlled outbox activation, the paused backlog is delivered in order. Events older than
  7 days are recorded as STALE without notifications.

## Rotate the webhook secret

The secret is the JWT passphrase in n8n and `N8N_WEBHOOK_SECRET` in Reports.

1. Disable the adapter (`N8N_ENABLED=false`) and redeploy Reports. Events stay in the outbox and Kafka.
2. Import the new value into the `huellamap-webhook-jwt` credential (`import-workflow.mjs` or the
   deployment script) and restart n8n.
3. Set the new `N8N_WEBHOOK_SECRET` in Reports and enable the adapter.
4. Re-schedule any rows dead-lettered with HTTP 401 or 403 during the change.

## Retention

`automation.settings` holds `max_event_age` (7 days), `receipt_retention` (30 days) and
`processing_lease` (2 minutes). A constraint keeps the retention at least one day longer than the
accepted age. Raise `max_event_age` only together with the Kafka retention and the retention. n8n
execution data is pruned after 168 hours (`EXECUTIONS_DATA_MAX_AGE`); successful executions are not
stored.

## Environment configuration

| Setting | Local (root `.env`) | QA / PROD (HM-37) |
|---|---|---|
| n8n image | Pinned 1.123.104 digest, same as QA | Same digest |
| n8n database | `n8n-db` container, `DB_TYPE=postgresdb` | Dedicated PostgreSQL database and roles; not created yet |
| `N8N_ENCRYPTION_KEY` | Random | SSM SecureString (exists for QA) |
| `N8N_DB_PASSWORD`, `N8N_AUTOMATION_DB_PASSWORD` | Random | New SSM SecureStrings |
| `N8N_DB_ADMIN_PASSWORD` | Random, bootstrap only | Database administrator, not stored on the n8n host |
| `N8N_WEBHOOK_SECRET` | `LOCAL_N8N_WEBHOOK_SECRET`, 32+ characters | Existing SSM parameter, regenerate to 32+ characters |
| Webhook credential | `jwtAuth` `huellamap-webhook-jwt` | Replaces the HM-36 Header Auth credential |
| Code node built-ins | `crypto` only, task runner enabled | Same |
| Executions | Success not stored, errors 168 h | Same |
| Reports TLS | Plain HTTP only on loopback or the explicit internal opt-in | HTTPS to the HM-36 proxy with the private CA in the truststore |

The QA deployment scripts (`scripts/n8n-remote.sh`, `automation/n8n/compose.yaml`) still deploy the
HM-36 configuration: SQLite in the data volume and a Header Auth credential. Importing this workflow
there requires, under HM-37: a PostgreSQL database with `db/automation-schema.sql` applied, the
DB environment variables above, the `jwtAuth` and `postgres` credentials, `NODE_FUNCTION_ALLOW_BUILTIN=crypto`,
`N8N_RUNNERS_ENABLED=true`, and an update of the post-deploy probe (expects 401 without a token).
Moving from SQLite to PostgreSQL re-creates the owner account and credentials; workflow history is
not migrated.

## Upgrading Reports to Flyway V8

V8 is additive and runs online. Existing `failed_event` rows are converted as follows:

- Unresolved rows without a schedule (stored unparseable messages) become MALFORMED dead letters.
- Unresolved scheduled rows keep their earlier count as `unavailable_retries` and restart the
  failure budget at 0, because before V8 every claim counted as an attempt.
- Resolved rows are unchanged.

Roll back by redeploying the previous Reports image only after confirming that no row depends on
`dead_lettered_at`; the earlier code ignores the new columns and would retry every scheduled row.

## Known test limitation

Tests that compare PostgreSQL timestamps across transactions assume a monotonic database clock.
On Docker Desktop for Windows the VM clock can step backwards when it resynchronizes, which
was observed once as a 365 ms regression (HM-42 backfill and report listing tests failing
together). It is an environment artefact, not a delivery defect; rerun the class to confirm.
