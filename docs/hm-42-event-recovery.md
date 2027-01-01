# Reports event replay and recovery

The Kafka topic carries at-least-once delivery keyed by report UUID. Search, Analytics and the n8n adapter maintain separate consumer groups. A consumer offset describes the next record to read. A committed database transaction can precede the Kafka offset commit, so restart and redelivery are expected behavior.

## Recovery matrix

| Situation | Recovery | Acceptance evidence |
|---|---|---|
| Consumer restarts with retained committed offsets | Restart the same deployment with the same group and data store | Lag decreases and redelivery leaves projections unchanged |
| Group offsets missing or below the retained floor | Save available offsets and create a new isolated group after measuring the gap | New group reaches the recorded barrier. Any missing history is recorded |
| Only one consumer fails | Repair that consumer or provision its replacement independently | Other groups and service databases continue unchanged |
| Crash after Search ledger commit | Restart and let the pending index operation retry | No unfinished or rejected operations remain for the target |
| Crash after Analytics commit | Restart the same group. Redelivery consults its transactional inbox | Facts and indicators remain unchanged |
| Poison record | Use the durable per-service PostgreSQL quarantine and supported repair command or endpoint | Verified Kafka coordinates and fingerprint. Resolved status after reprocessing, or explicit unrecoverable status |
| Kafka history expired | Seed a fresh projection with Reports snapshots plus overlapping live events | Current state compares with Reports. Historical figures remain partial |
| Snapshot request times out or a batch fails | Read progress and retry the same job and batch | The cursor and outbox events advance together |
| Candidate reconstruction fails checks | Keep the current reader active and preserve the candidate for diagnosis or abandon it through the supported Search command | Live reader remains available |

## Capture the recovery boundary

Run Kafka tools from an approved administrative shell. The examples only read metadata. Use the broker and topic for the authorized environment.

```bash
kafka-get-offsets.sh --bootstrap-server "$BROKER" --topic "$TOPIC" --time -2
kafka-get-offsets.sh --bootstrap-server "$BROKER" --topic "$TOPIC" --time -1
kafka-consumer-groups.sh --bootstrap-server "$BROKER" --describe --group "$GROUP"
```

Record topic identity, partitions, earliest and exclusive end offsets, committed offsets and lag. An offset below earliest is unrecoverable from that broker. An offset above end can indicate topic replacement or truncation. Stop promotion and investigate either mismatch. A new group is preferred to an offset reset. For an explicitly authorized reset on a stopped, isolated recovery group, first use the Kafka CLI `--reset-offsets --group "$RECOVERY_GROUP" --topic "$TOPIC" --to-earliest --dry-run`. Compare every proposed offset with the recorded range and recover only that group. No HM-42 commands execute a reset automatically.

## Reports snapshot backfill

The Reports database is authoritative. The admin interface is disabled by default using `REPORTS_BACKFILL_ENABLED`. The outbox publisher and n8n delivery have independent controls. Enabling the endpoint only lets administrators enqueue snapshots. Keep the live outbox paused until its separate controlled activation is approved. Reports V7 and Analytics V2 need a reviewed migration rollout. An environment still on Reports V3 also needs the intervening migrations reviewed.

Use the authenticated API below with a short-lived ADMIN token over verified TLS. Keep the token in the authorized shell or HTTP client and exclude it from history and logs.

| Request | Purpose |
|---|---|
| `PUT /api/reports/admin/backfills/{jobId}` | Start or recover a job using a client-generated UUID and the same JSON scope |
| `GET /api/reports/admin/backfills/{jobId}` | Read committed progress |
| `POST /api/reports/admin/backfills/{jobId}/batches/{nextBatch}?limit=25` | Process at most 100 reports and return the next sequence number |

A request body of `{}` selects the existing population. `reportId` selects one aggregate. `createdFrom` and `createdBefore` accept ISO-8601 instants for an inclusive lower bound and exclusive upper bound. Reusing a job ID with a different scope returns 409. Repeating an acknowledged batch returns current progress. Future sequence numbers return 409. Operators can resume by rereading `nextBatch`. A full-sized last batch is followed by an empty batch to prove exhaustion. The response reports queued snapshots, not Kafka acknowledgements. The audit log records job UUID, batch and counts, without payloads or tokens.

For a controlled run, set `$baseUri` to the verified Reports origin and load `$headers`
in memory from your approved ADMIN login. Keep the generated job ID and scope with
the maintenance record. The example selects one known report. Use the same ID
and scope when resuming.

```powershell
$jobId = [guid]::NewGuid()
$jobUri = "$baseUri/api/reports/admin/backfills/$jobId"
$scope = @{ reportId = $reportId } | ConvertTo-Json
$progress = Invoke-RestMethod -Method Put -Uri $jobUri -Headers $headers -ContentType 'application/json' -Body $scope
while (-not $progress.complete) {
    $batchUri = "$jobUri/batches/$($progress.nextBatch)?limit=25"
    $progress = Invoke-RestMethod -Method Post -Uri $batchUri -Headers $headers
    $progress | Select-Object id, nextBatch, enqueuedCount, complete
}
```

If a batch returns 503 or the client loses its response, inspect the job with
`Invoke-RestMethod -Uri $jobUri -Headers $headers`, use the persisted `nextBatch`,
and retry within the maintenance window. Review sanitized logs before retrying
persistent failures.

Each job records a start cutoff and scans report UUIDs in ascending order. A locked job row serializes batch requests. Each report row is locked before reading its state and version. Snapshots and the updated cursor commit in the same PostgreSQL transaction. Snapshot IDs are stable per job and report. Keep the job checkpoint for as long as its requests may be retried. Restoring that checkpoint and the outbox from different backup boundaries invalidates this guarantee. A distinct job emits distinct IDs at the same aggregate version, which Search and Analytics treat as equal state when content matches. Terminal reports are included as removals or closed facts. A report physically absent from Reports cannot emit a snapshot. Recover onto a clean projection and exclude pre-boundary records from the current-state seed. Replaying an old create for a physically deleted ID can resurrect it when no authoritative terminal row survives.

Capture a Kafka end position for each partition before starting the scan. For current-state recovery, initialize the fresh, inactive recovery group at those exact offsets. Prepare a CSV containing topic, partition and offset per row. Inspect the result of `kafka-consumer-groups.sh --bootstrap-server "$BROKER" --group "$RECOVERY_GROUP" --reset-offsets --from-file "$BOUNDARY_CSV" --dry-run`. Use the reviewed equivalent with `--execute` only in an authorized recovery window for that isolated group. Reject any mismatched topic, offset or group. Recheck that the boundary is still retained before publishing or promoting. The backfill is an online sweep, so consume live events from that boundary while applying snapshots. An in-flight create can commit after the scanner passes its UUID. The overlapping event stream must be available for that create and subsequent updates. Verify partitions, offsets and outbox acknowledgements through a second barrier captured after snapshot publication. Never equate the batch completion flag with complete source coverage.

## Search and Analytics reconstruction

- Search with a complete retained log uses the supported `rebuild` runner with `SEARCH_REBUILD_AUTO_PROMOTE=false`. It records a barrier and replays into a new index generation while live writes update both generations. Use the supported promotion command only after the barrier and integrity checks. See [Search operations](search-service.md).
- Search with missing history uses a fresh isolated Search database, consumer group and index aliases. Seed it using authoritative snapshots and the overlapping live stream. The existing generation runner rejects a missing retained-log prefix. Keep that safeguard in place. Route readers to the isolated rebuilt instance only after comparison.
- Analytics uses a fresh database and a new group starting at the earliest retained offsets. Compare aggregates and facts where full history exists. With an expired history compare current facts with Reports and disclose partial historical coverage. History-gap flags are conservative and sticky. Analytics V2 marks existing coverage rows unverified because the old table recorded only endpoints. A clean replay can establish continuity if records still exist. The flag cannot distinguish intentional broker control offsets from missing data and can conservatively mark such a stream incomplete.
- Preserve the current deployments and data while evaluating a candidate. If a routing cutover fails, route back to the previous instance if it remained caught up. An old Search index generation may stop receiving writes after promotion. To restore it safely, replay the missed range or rebuild a fresh generation. Avoid manually moving the Elasticsearch alias independently of the generation registry.

Require each partition to reach the recorded barrier, lag to remain within the agreed window, and all relevant outbox, projection and quarantine failures to be resolved or individually accepted by an operator. Compare candidate membership against the authoritative inventory to detect missing and orphaned IDs. Compare versions, lifecycle status, valid-until filters, consented image references and Analytics facts at the same boundary. Zero lag alone does not prove source completeness. Analytics verifies every current broker partition and its end offset before it reports complete history. An unseen non-empty partition, lag, or unavailable broker metadata leaves coverage unverified. The Analytics Kafka principal needs permission to describe the source topic and read its offset metadata. Operators still verify the topic identity and recorded offsets before promotion. Historical transitions and missing cohorts cannot be recovered from current snapshots.

## Persistent deduplication and retention

Local Kafka is configured for seven days or the partition size limit, whichever truncates first. Search and Analytics retain inbox and resolved quarantine rows for 30 days and open quarantine for 90 days by default. Verify actual settings and retained offsets before each operation. Current durable version ledgers and facts outlive the inbox. Older v2 events cannot overwrite newer state after inbox pruning. Identical equal versions are no-ops. Contradictory equal versions are quarantined. Legacy v1 carries less information and has no comparable aggregate version. Treat replays outside the supported retained window as a reviewed isolated recovery.

n8n may receive eligible business events only after contract and authorization review. Snapshots and unsupported schema versions are excluded by the existing HTTP adapter on live and failed-event paths. The definitive workflow needs a persistent unique key per event and action, a durable execution state and an idempotent downstream side effect or recoverable result. Retain its key for at least the maximum authorized replay and retry window. Reject older operations unless the action can safely prove prior completion. Reports' Kafka inbox alone cannot make a remote side effect exactly once across a crash between the webhook and the local commit. HM-43 implements this in the n8n PostgreSQL `automation` schema; see the [n8n automation runbook](n8n-automation-runbook.md).

## Reports publisher quarantine and replay

Reports V11 adds an outbox parking timestamp without rewriting existing rows. Deploy
the migration before starting the new publisher. During rollback to an older
binary, keep the outbox disabled until parked events are resolved. Earlier binaries
do not filter parked events.

Inspect only event ID, aggregate ID, attempts, timestamps and reason. A contract
failure is parked immediately. Broker delivery failures are parked after the
configured maximum attempts (360 by default). Producer acknowledgement can be
lost, so a replay preserves the original event ID and aggregate key. Consumers
must continue to deduplicate and reject stale versions.

To replay a transport failure, stop all Reports publishers and wait for any active
claim to expire. In a reviewed, private database transaction run the following
statement for exactly one previously inspected event ID. Check that one row was
returned before committing. Restart the publishers and verify the event ID is
acknowledged and the projections remain consistent. Invalid contract rows need
source repair and a reviewed recovery snapshot, rather than automatic replay.

```sql
UPDATE outbox_event
   SET parked_at = NULL, claimed_until = NULL, attempts = 0
 WHERE id = :'event_id'::uuid
   AND published_at IS NULL AND parked_at IS NOT NULL
   AND last_error <> 'INVALID_EVENT_CONTRACT'
   AND (claimed_until IS NULL OR claimed_until < now())
RETURNING id, aggregate_id;
```

The service records pending count, parked count, and oldest pending age through
Micrometer. The application logs REPORTS_OUTBOX_BACKLOG_ALERT when an event is
parked or the pending age exceeds the configured threshold (120 seconds by
default), and REPORTS_OUTBOX_BACKLOG_RECOVERED once both conditions clear. Set up a
private alert route for those markers and verify delivery in the QA outage exercise.
No monitoring endpoint is exposed by this change.

### Disable or roll back the publisher

Set `HUELLAMAP_EVENTS_OUTBOX_ENABLED=false` in Reports and restart it. In QA: `python scripts/clean_account.py events @qa --set outbox=off`. Reports
keeps accepting changes and stores their events, and nothing is lost or published. Turn it on again and the stored events leave in their order. While it
is off, Search, Analytics and Map do not see the new changes, and the age alert is expected.

### Outage exercise of 2026-12-31 (HM-69)

Local stack with the nine images of the sealed release and **two instances of Reports publishing at once**. QA was not used.

| Check | Result |
|---|---|
| Kafka stopped from 22:12:15 to 22:22:27, with 25 reports created and closed | 50 events pending, none parked |
| Recovery | All 50 published 11 seconds after Kafka returned. The creation before the closure in the 25 reports, in the database and in the topic |
| Events sent more than once, or missing | 0 and 0 |
| Effects | Search and Analytics: 50 events, 50 distinct, all applied. Map: the 25 reports closed, nothing in quarantine. None of them is public in Search |
| Alert | `REPORTS_OUTBOX_BACKLOG_ALERT` in both instances during the outage, and `REPORTS_OUTBOX_BACKLOG_RECOVERED` in both after it |
| An event with an invalid schema | Parked with `INVALID_EVENT_CONTRACT` and never published. A later event was published |
| Publisher off, five reports, publisher on | 5 pending while off. 0 pending after it, in order |

**Limit to know:** the attempts are counted per event, and two instances use them faster. After 10 minutes the most retried event had 337 of its 360 attempts. A
longer outage, from about 10.7 minutes with two instances, can park events as transport failures. They are not lost, but they need the replay above. Before a planned
outage, turn the publisher off.
