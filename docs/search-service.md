# HM-39 Search Service

Search answers `GET /api/search/reports` from an Elasticsearch read projection
of Reports. Elasticsearch is not a source of truth: Reports owns the data and
Search rebuilds the index from Reports events. Search never reads the
Reports database and never calls Reports while it serves a query.

```
Reports outbox ──► Kafka reports.events ──► Search consumer (group search-service)
                                             │  translate + validate (tolerant reader)
                                             │  PostgreSQL `search`, one transaction:
                                             │    inbox + version ledger + pending index operation
                                             ▼
                      versioned write (external_gte) to every ACTIVE/BUILDING generation
                                             │
            GET /api/search/reports ◄────────┘ alias huellamap-reports (read only)
```

## Architecture

The service uses a hexagonal layout under `services/search-service/src/main/java/org/huellamap/search`:

| Layer | Contents |
| --- | --- |
| `domain` | `ReportDocument` (public projection and its fingerprint), `ReportChange`, `ProjectionPolicy` (ordering rules), `SearchCriteria`, `SearchResult`. No framework imports. |
| `application` | Use cases `ProjectReportEventUseCase`, `ManageIndexGenerationsUseCase` (`IndexGenerationService`) and `SearchReportsUseCase`, plus `IndexSynchronizer`. Ports out: `ReportIndexWriter`/`Reader`, `ProjectionLedger`, `PendingIndexOperations`, `GenerationRegistry`, `IndexAdministration`, `ReportEventLog`, `DeadLetterStore`, `UnitOfWork`. |
| `adapter/in` | Kafka listener, translator, failure classifier, recoverer, consumer recovery, metrics, health and the replay reader (`KafkaReportEventLog`). REST controller. A thin rebuild runner. Scheduled index synchronization. |
| `adapter/out` | Elasticsearch index and index admin. JDBC ledger, pending operations, generation registry, dead-letter store, retention job and transaction template. |
| `config` | Composition root, security, OpenAPI. |

Patterns, and why each one is here:

- **CQRS at service level.** Reports is the write model and Search is a
  separately scaled and stored read model.
- **Idempotent consumer.** An inbox (`processed_event`, keyed by projection
  and eventId) means a redelivered event is never decided twice.
- **Version ledger as the ordering authority.** `projection_state` stores
  three things: the last applied aggregate version, whether the report is
  currently removed, and the fingerprint of the applied content.
  Elasticsearch only ever receives versioned writes and deletes
  (`version_type=external_gte`). A 409 means a newer version is already
  there, and the write is never retried without the version.
- **Pending index operations (`index_operation`).** The ledger decision and
  the Elasticsearch operation it implies are committed together, then
  applied. A crash or an outage between the two leaves a durable pending
  operation instead of a silent divergence.
- **Repository/Adapter.** Every infrastructure dependency sits behind a port,
  so the application tests run with in-memory fakes.
- **Tolerant reader.** The service ignores unknown fields and event types,
  and it rejects a broken message with a stable reason code.
- **Index generations behind a read alias.** Rebuilds happen without downtime.
  The registry in PostgreSQL, not an alias, decides where writes go.

## Event contract and its current gap

The service consumes `reports.events`. The key is the aggregateId and the
envelope is `ReportEventEnvelope`. Fixtures live in
`contracts/events/reports/v1` (what Reports emits today) and
`contracts/events/reports/v2` (the proposal).

**Gap:** the v1 payloads are `ReportCreated {reportId, publisherId, type,
species, createdAt}`, `ReportUpdated {reportId, actorId}` and
`ReportClosed {reportId, actorId, reason}`. They carry no searchable state
(description, breed, colors, location, status, validity, images) and no
aggregate version. A projection cannot be built from them without calling
Reports, and the task forbids that. Search therefore handles them like this:

| Event | v1 handling | v2 handling |
| --- | --- | --- |
| ReportCreated / ReportUpdated | recorded as `SKIPPED` (deduplicated, not indexed) | upsert of the public snapshot, ordered by `aggregateVersion` |
| ReportClosed | removal without a version (see below) | versioned removal |
| ReportSnapshot (new) | — | upsert, or removal if not PUBLISHED; used to republish |
| unknown types | `SKIPPED` | `SKIPPED` |

**Removal is not terminal.** In Reports today, `close()` moves a PUBLISHED
report to CLOSED or REMOVED with `version + 1`, and there is no reopen path.
Expiry is decided by `validUntil`, not by status. Nothing in the event
contract promises that a closure is final, so Search treats a removal as one
more version. Older events can never bring the report back, and a later
version publishes it again (for example a `ReportSnapshot` republication or a
future reopen).

A v1 `ReportClosed` has no version. Search deletes with the last version the
ledger applied and marks the state as an *unordered removal*. A later
versioned upsert is then quarantined as `UNORDERED` for review. The exception
is a `ReportSnapshot`, which is authoritative and is applied.

**Images.** Search indexes an image only when `publicDisplay` is the JSON
boolean `true`. A missing, `null`, `"true"` or `1` value drops it. The
proposed v2 schema marks the flag optional and the `report-created` fixture
omits it, so that fixture's image is not indexed. Making the flag required in
v2 is part of the pending contract coordination with Reports and Analytics.
This branch does not modify the shared contract.

**schemaVersion** must be a JSON integer ≥ 1. Values such as `2.5`, `2.0` or
`"2"` are rejected as `INVALID_SCHEMA_VERSION`.

**Proposal for Reports.** The change is additive and stays inside `payload`,
because Reports deserializes the envelope with
`fail-on-unknown-properties: true`. The schema is in
`contracts/events/reports/report-event.v2.schema.json`. Reports has not been
modified.

1. Add `schemaVersion: 2` and `aggregateVersion` (the `reports.version` column) to every payload.
2. Add a `report` object with the `PublicReportResponse` shape to Created and
   Updated. Its coordinates are already approximated and it lists public
   images only.
3. Add a `ReportSnapshot` event and an admin job that republishes every
   PUBLISHED report. Kafka retention is 7 days, so a full rebuild needs a
   fresh snapshot.
4. Extend the n8n sanitizer allow-list only if n8n should see the new fields.
   Otherwise it keeps dropping them.

Until Reports emits v2, keep `SEARCH_CONSUMER_ENABLED=false` in QA. The
index stays empty but valid.

## Reliability

### Processing an event

1. One PostgreSQL transaction does the locking and the decision:
   - It takes a shared lock on the generation registry.
   - It locks the report's ledger row in every write generation: ACTIVE and,
     during a rebuild, BUILDING.
   - It decides the outcome:

   | Outcome | Meaning | Index | Quarantine |
   | --- | --- | --- | --- |
   | `APPLIED` | newer version | pending operation enqueued | — |
   | `DUPLICATE` | same eventId already decided | pending operation (if any) flushed again | — |
   | `UNCHANGED` | same version, same fingerprint, new eventId | — | — |
   | `CONFLICT` | same version, different content | — | `CONFLICT` |
   | `STALE` | older version (update or removal) | — | — |
   | `UNORDERED` | versioned upsert after an unversioned removal | — | `UNORDERED` |
   | `SKIPPED` | v1 or unknown event | — | — |

2. After the commit, `IndexSynchronizer` takes the pending operation under
   `FOR UPDATE SKIP LOCKED`, applies it with its external version and deletes
   the row. A newer pending operation for the same report replaces an older
   one.
3. Only then does the listener return, and the offset is committed
   (`AckMode.RECORD`).

If step 2 fails, the ledger decision and the pending operation stay in
PostgreSQL. Two paths bring them to Elasticsearch:

- The redelivered event comes back as `DUPLICATE` and flushes the operation
  again.
- Independently, `IndexSynchronizationJob` sweeps pending operations every
  30 s (`huellamap.search.retry.synchronizer-interval`). This also covers a
  process that died after committing.

If Elasticsearch rejects a document (HTTP 400 or 413), the failure is
permanent. The latest operation is retained in a rejected state and quarantined as `INDEX_REJECTED`.

### Failure classification

| Kind | Examples | Handling |
| --- | --- | --- |
| Permanent | `InvalidReportEventException` anywhere in the cause chain: invalid JSON, a missing or invalid field, a key mismatch, an unsupported or non-integer schema version | No retry. The record is quarantined, then the offset is committed. |
| Transient | everything else: PostgreSQL, Elasticsearch or Kafka unavailable, timeouts, unexpected bugs | Bounded exponential retries (`max-retries` 8; 1 s ×2 up to 30 s). Then the container is **paused** for `recovery-pause` (2 min) without committing, and it resumes on the same record. |

Unknown errors are transient on purpose. Retrying a bug costs a pause, while
classifying it as permanent would silently skip an event.

### Quarantine (`dead_letter_event`)

Each quarantine entry stores the following:

- the coordinates: topic, partition and offset
- the eventId, only if it is a UUID
- the report id, when known
- a reason code and a fixed technical detail
- the payload's SHA-256 and byte size

**The message body is never stored**, because it can contain descriptions or
contact details. To inspect a quarantined message, read it from Kafka by its
coordinates while it is within retention and compare the hash. If the
quarantine insert fails, the offset is not committed.

### Observability

| Metric | Tags |
| --- | --- |
| `search.events.processed` | `outcome` |
| `search.consumer.failures` | `category` (`database-unavailable`, `index-unavailable`, `invalid-event`, `unexpected`…), `kind` |
| `search.quarantine.stored` | `reason` |
| `search.consumer.lag` | `partition` |
| `search.consumer.suspended` | 1 while paused |
| `search.index.pending.operations` | — |

`/actuator/metrics` requires authentication. `/actuator/health/consumer`
reports `running`, `suspended`, `resumesAt`, `lag` and the last failure
category. Its details are public, because they hold only operational
counters with no report data. It reports `OUT_OF_SERVICE` while suspended or
after repeated failures.

### Privacy

- The index holds no `publisherId` or `actorId`, no closure reason and no
  storage keys.
- Coordinates are rounded to 3 decimals (about 110 m).
- It keeps only images with `publicDisplay: true`, and only JPEG, PNG or WEBP.
- Queries always filter on `status=PUBLISHED` and `validUntil > now`.
- `mappings.dynamic: strict` means a new field cannot leak in by accident.

### Retention (`RetentionJob`, daily at 03:15)

| Data | Kept | Setting |
| --- | --- | --- |
| `processed_event` (inbox) | 30 days | `huellamap.search.retention.inbox` |
| resolved quarantine entries | 30 days after resolution | `retention.resolved-quarantine` |
| open quarantine entries | 90 days | `retention.open-quarantine` |
| `projection_state` (ledger) | indefinitely, one small row per report and generation | needed for ordering |

The inbox window is longer than Kafka retention (7 days), so a redelivery is
still recognized. A redelivery older than that is still safe, because the
ledger version rejects it.

## Rebuild / replay

A rebuild never touches Reports or its database. It is a use case
(`IndexGenerationService`) driven by a thin runner:

```bash
# local (same image in ECS: task family huellamap-qa-search-rebuild)
SPRING_PROFILES_ACTIVE=rebuild SEARCH_REBUILD_TARGET_INDEX=huellamap-reports-v2 \
SEARCH_REBUILD_ACTION=rebuild SEARCH_REBUILD_AUTO_PROMOTE=false java -jar target/search-service.jar
# later: SEARCH_REBUILD_ACTION=promote (or abandon) with the same target
```

1. **Create** `huellamap-reports-v2` from `elasticsearch/reports-index.json`.
2. **Register with a barrier.** Under the registry's exclusive lock, the job
   reads the Kafka end offset of every partition and stores it in
   `generation_barrier`. It then marks the generation BUILDING. Every live
   event processed after the lock is released is written to both ACTIVE and
   BUILDING, and every event before the barrier is in the log, so nothing
   falls between the two.
3. **Replay** from the beginning with the reader group
   `search-service-rebuild-<index>`:
   - The reader is explicitly assigned to all partitions and commits after
     each batch.
   - It runs until its position on **every partition** is at or past the
     barrier. Completion is decided by offsets, not by time.
   - `SEARCH_REBUILD_MAX_DURATION` (default 2 h) only aborts a stuck job. A
     rerun resumes from its committed offsets.
   - Replay and live writes to the same report serialize on the ledger row,
     and versioned writes make their order irrelevant.
4. **Promote**, automatically with `AUTO_PROMOTE=true` or with the action
   `promote`:
   - The job re-verifies the barrier from the committed offsets.
   - Under the exclusive lock, it moves the read alias atomically and flips
     the statuses: the new generation becomes ACTIVE and the old one RETIRED.
   - Live writers wait on the lock for those milliseconds. No event is
     written to a generation that is no longer a target.
5. **Abandon** marks a BUILDING generation ABANDONED, so live writes to it stop.

Retired indices are kept for comparison, and deleting them is a manual
operation. Events older than Kafka retention can come back only through
Reports republishing `ReportSnapshot`.

## API

`GET /api/search/reports` is anonymous, like the public Reports reads. A
bearer token is optional. If one is sent, it must be valid: right issuer, an
accepted audience, and a UUID subject. Every other path is denied.

**Temporary audience compatibility.** Identity does not issue a
`search-service` audience yet. The default `OIDC_AUDIENCES` is therefore
`search-service,reports-service`, so tokens minted for the Reports client are
accepted.

- This only lets a caller send a token it already has to a public, read-only
  endpoint. It grants no extra data.
- Once Identity issues the `search-service` audience, set
  `OIDC_AUDIENCES=search-service`. No code change is needed.
- `SecurityConfigTest` covers both the default and the restricted
  configuration.

| Parameter | Notes |
| --- | --- |
| `q` | Full-text search, ≤200 chars, Spanish analyzer, accent-insensitive, fuzzy |
| `type`, `species`, `sex` | Repeatable enum filters |
| `breed`, `locality`, `animalSize`, `ageRange` | Exact match, case and accent insensitive |
| `color` | Repeatable, up to 5 (all must match) |
| `nearLatitude`, `nearLongitude`, `radiusMeters` | Geo filter; radius defaults to 5000 and can be at most 100000 |
| `sort` | `RELEVANCE` (default with `q`), `NEWEST` (default), `OLDEST`, `EXPIRING_SOON`, `DISTANCE` |
| `page`, `size` | size 1–50 (default 20); page × size + size ≤ 10000 |

Errors use RFC 7807 problem details: 400 for invalid input and 503 when the
index is unavailable. The spec is exported to
`contracts/openapi/search-service.json`. In local runs, Swagger UI is at
`/swagger-ui.html`.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `SEARCH_DB_URL` / `_USER` / `_PASSWORD` | `localhost:5435/search` | Ledger database (QA: `search` on RDS, verify-full) |
| `SEARCH_ELASTICSEARCH_URIS` / `_USERNAME` / `_PASSWORD` | `http://localhost:9290` | QA: data host, user `huellamap_search` |
| `KAFKA_BOOTSTRAP_SERVERS`, `REPORTS_KAFKA_TOPIC` | `localhost:9092`, `reports.events` | Event source |
| `SEARCH_CONSUMER_ENABLED` | `false` | Starts the consumer |
| `SEARCH_CONSUMER_GROUP` | `search-service` | Exclusive group |
| `OIDC_ISSUER_URI`, `OIDC_JWKS_URI`, `OIDC_AUDIENCES` | local Keycloak; `search-service,reports-service` | Optional bearer validation |
| `SEARCH_MODE` | `live` | `rebuild` runs the job and exits |
| `SEARCH_REBUILD_TARGET_INDEX`, `SEARCH_REBUILD_ACTION`, `SEARCH_REBUILD_AUTO_PROMOTE`, `SEARCH_REBUILD_MAX_DURATION` | —, `rebuild` (or `promote`, `abandon`), `false`, `2h` | Rebuild job |

The profiles are:

- `qa`
- `prod`: Swagger UI and API docs are off.
- `rebuild`: no web server.

## Running

Run from `services/search-service` using Java 21 and Docker for the integration tests.

```powershell
.\mvnw.cmd -B test
.\mvnw.cmd -B verify
```

On Linux or macOS, use `./mvnw` with the same Maven goals. Test events are synthetic classpath
resources owned by Search. They do not establish the shared Reports event contract.

The integration tests run against apache/kafka 3.9.0, the version used in
compose and QA. Kafka 3.9 rejects the controller listener that
Testcontainers' `KafkaContainer` derives from `CONTROLLER://0.0.0.0`, so
`IntegrationTestSupport` overrides `KAFKA_LISTENERS` to bind the controller
to `localhost:9094`. Each integration test class uses its own topic, consumer
group, index alias and PostgreSQL database.

## Deferred integration

Search has not been deployed to QA. The shared Reports v2 proposal and producer, Nx and
root Compose wiring, Terraform, RDS provisioning, selective CI, audience and gateway changes
require separate reviews. The existing Java CI job runs Reports and does not validate Search.
Until its dedicated job lands, run Search's Maven Wrapper verify with Docker and retain the
local test evidence. Keep the Reports outbox paused until the shared integration is approved.

### Recovery after an interrupted promotion or index rejection

The PostgreSQL active generation is authoritative during reconciliation. Promotion requires both
the replay barrier and an empty index-operation queue for the target generation, including
rejected operations. Automatic promotion drains a bounded batch under the generation lock and
briefly retries when another worker still holds an operation. Explicit promotion refuses
unfinished work. Writers and replay decisions share the generation lock. If promotion
fails, the service attempts to restore the read alias to the committed active generation.
Bootstrap and abandonment also reconcile the alias under the exclusive lock, including after
abrupt termination. A replay refuses to skip retained-log gaps. Provide a complete source
snapshot before rebuilding when the required history is no longer in Kafka.

An Elasticsearch rejection retains the latest projection operation without retrying it in
the scheduled sweep. Once the cause is corrected, run the one-off rebuild profile with
`SEARCH_REBUILD_ACTION=REPAIR`, `SEARCH_REBUILD_TARGET_INDEX`, `SEARCH_REBUILD_REPORT_ID`
and `SEARCH_REBUILD_VERSION`. The job matches and locks the rejected version before applying it.
On success it removes the pending operation and resolves its quarantine entries. A version
superseded by a newer decision cannot be repaired with this command.
