# Reports event contracts

Reports owns the report state and the Kafka contract. Search and Analytics own their projections and consume independently. The n8n webhook is a separate, reduced contract.

| Field | Meaning |
|---|---|
| eventId | Outbox row UUID. The publisher reuses it after failures. Consumers must tolerate at-least-once delivery. |
| aggregateId | Report UUID and Kafka partition key. It equals both report identifiers where present. |
| payload.schemaVersion | Missing means historical v1. Canonical messages explicitly set 2. Malformed or newer versions are quarantined by the projection consumers. |
| payload.aggregateVersion | Persisted report revision beginning at zero. Updates and closures increment it. A snapshot retains the current version. |
| payload.origin | Optional, from HM-80. `{"kind": "EXTERNAL", "postId": …}` in every event of a report that was published from an external post. Absent for the reports of people. Deduplication ignores those events, because it already knows the post. |
| eventType | ReportCreated, ReportUpdated, ReportClosed or ReportSnapshot. |
| occurredAt | Actual creation, update or closure time for v2 changes. For a snapshot, the time it was enqueued. Historical v1 values may reflect delivery or enqueue time. |
| published_at | Local outbox bookkeeping after Kafka acknowledgement. Never a business timestamp. |

ReportCreated and ReportUpdated include published state. ReportClosed includes the resulting terminal state with matching closure reason and actual closure time. Closing with REMOVED produces REMOVED. Other supported reasons produce CLOSED. Reports currently cannot reopen a terminal report. Reaching validUntil does not automatically close a report.

A snapshot contains the authoritative state at one persisted version. The repository locks the report before building and enqueuing it. This capability has no scheduled job or public endpoint. Domain changes and their outbox rows are committed atomically. Kafka delivery occurs later and retries can duplicate a message. Consumers use event identity and report version to converge despite retries and out-of-order delivery.

The projection includes coarse public coordinates and published report attributes. Publication requires an explicit boolean true per image. Identifiers for actors and owners, signed URLs, storage keys, accuracy and exact coordinates are excluded. Terminal state omits description, coordinates and image references. Analytics retains only statistical dimensions. Published descriptions remain user-provided content.

## Compatibility and rollout

| Input | Search | Analytics | n8n transformation |
|---|---|---|---|
| Historical v1 create | Skip, no searchable state | Minimal classification and creation time | Flat allowlist with schemaVersion 1 |
| Historical v1 update | Skip | Skip | Flat allowlist with schemaVersion 1 |
| Historical v1 close | Remove using legacy ordering safeguards | Reason and terminal status, closure time unknown | Flat allowlist with schemaVersion 1 |
| Canonical v2 changes | Versioned upsert or removal | Full dimensions and explicit closure time | Reduced flat fields with schemaVersion 2, same event identity |
| Canonical v2 snapshot | Upsert published state or remove terminal state | Apply authoritative version and lifecycle | Skip without a webhook, including during failed-event recovery |
| Unknown type | Skip | Skip | Forwarded; the workflow answers 422 and Reports dead-letters it |
| Invalid or newer schema | Quarantine | Quarantine | Dead-lettered by Reports without a webhook |

The projection readers also tolerate draft v2 samples used in earlier local integrations. Draft closure messages missing state and closure time carry less information. Terminal draft snapshots may only provide updatedAt. Canonical schemas reject these omissions. The webhook forwards allowlisted scalar fields plus the declared schemaVersion (1 when the Kafka payload omits it), uses aggregateId as reportId and uses eventId as the Idempotency-Key header. Each delivery carries a short-lived HS256 bearer token bound to the eventId and the SHA-256 of the body (HM-43). See [automation/n8n/README.md](../../../automation/n8n/README.md).

Deploy both compatible consumers before deploying the v2 producer. Keep live publication disabled until readiness, retention and offset position have been checked and automation policy is approved. On rollback, pause publication, preserve consumer offsets and retain readers capable of processing already emitted v2. Expired Kafka history cannot recover complete lifecycle cohorts. Snapshots can reconcile current state with available versions. They cannot reconstruct missing intermediate changes. A backfill needs a reviewed report inventory, bounded batches and a consistent Kafka offset boundary, and belongs to its own delivery.

The HM-41 build uses the Reports migrations already present in the source tree. Apply the existing schema-upgrade review separately if the target is still on Flyway V3. Historical v1 records may already contain publisher or actor identifiers. Limit broker and replay access accordingly. The v2 producer and webhook exclude those fields from new outputs.

Additive changes must preserve existing readers. Breaking changes require a new schema version and migration plan. Correlation IDs and separate archive or state-change events are outside the current Reports model. The repository CI does not yet enforce compatibility or run Search, Analytics and the opt-in cross-service test.

## Local validation

Run the Maven Wrapper in each of the three service directories. The optional cross-service test uses real Kafka 3.9.0, PostgreSQL and Elasticsearch with dynamic ports. Run only the named test so its outbox starts empty. Install Python jsonschema in the environment used by Maven. From the repository root in PowerShell:

```powershell
python contracts/events/reports/validate.py
Push-Location services/search-service
.\mvnw.cmd -B verify
Pop-Location
Push-Location services/analytics-service
.\mvnw.cmd -B verify
Pop-Location
Push-Location services/reports-service
.\mvnw.cmd -B verify
.\mvnw.cmd -B '-Dtest=ReportsServiceIntegrationTest#publishesActualReportsEventsToSearchAndAnalytics' '-Dhm41.e2e=true' test
Pop-Location
```
