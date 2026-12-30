# HM-54 — Shared event validation

Run python contracts/events/validate.py. CI also reads fixtures from the exact PR base and checks those against the proposed schemas. That detects incompatible changes covered by the examples; an incompatible change to an existing schema still requires a new version and an independent compatibility review.

| Event family | Transport and consumers | Validation |
|---|---|---|
| Reports v1/v2 | Kafka, keyed by report ID. Search, Analytics, Map and Deduplication consume their supported versions. | Reuse the Reports validator. Consumers handle replay, missing versions and stale events. |
| Reports webhook | Existing n8n delivery contract | Keep the established fixture and semantic validation. |
| post.collected | RabbitMQ to Enrichment | Existing Scraper sample. |
| post.enriched | RabbitMQ to Deduplication | v1 review fixture. |
| post.assessed | RabbitMQ to Reports once approved | v1 review fixture. Retain the highest revision per post and use stable event IDs on replay. |
| Organization batch and export | Pending HM-71/HM-54 | Agree the envelope and routing with Claude before adding a schema. |

RabbitMQ routing remains provisional pending HM-53 review. Reports Kafka and Map projections keep their existing envelope. An assessment eligibility field is informational and must never authorize publication. The schema rejects private metadata fields in the tested envelopes. Sanitizing free text and images remains a producer responsibility. This work does not enable real event delivery, change the producer payloads or approve draft schemas.

## Decisions for joint review

The current HM-72 producer derives eventId from postId and revision and embeds the original enrichment. The draft validator verifies the shared post and correlation identifiers and the deterministic assessment identifier. These checks describe the current producer. They do not approve the schema.

For Reports, review a transactional inbox keyed by post and revision, a monotonic latest-revision check, a unique external source key, and acknowledgement after durable commit. A newer assessment must not silently mutate an already published authoritative report. Agree which cases produce an exception for an ADMIN, how rejected revisions affect later assessments, and how native Kafka events avoid import loops. The recommendation is subject to Reports policy; eligibleAction carries no publication authority.

HM-71's published branch did not provide an Organization implementation at inspection. Leave event names and payloads undecided until Claude confirms the actual batch and export use cases, idempotency keys, authorization and whether a message carries an export reference. Reuse the existing envelope and report linkage without native producer changes. No Organization schema or fixture is promoted by this work.

Reports v2 accepts optional EXTERNAL origin metadata with a postId UUID, including the native examples that omit it. Before enabling external publication, deploy the Deduplication consumer from HM-80 (#247) that ignores imported Reports events. The optional origin field does not authorize publication.
