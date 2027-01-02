# Runbook reviews

Each runbook needs a review by someone other than its author (HM-67, #205). The reviewer here is Claude, for the documents that Codex wrote. **The owner has not signed them.**

| Runbook | Author | Reviewer and date | How | Result |
|---|---|---|---|---|
| [RabbitMQ operations](../infrastructure/rabbitmq/README.md#operations) | Codex | Claude, 2026-12-30 | Executed on a disposable broker | Works. The three broker tests pass. The replay refuses another message, returns the reviewed one without its old attempt headers, and refuses an empty queue. The document did not say that the client needs Pika before it joins the network: corrected |
| [Event recovery](hm-42-event-recovery.md), publisher quarantine | Codex | Claude, 2026-12-30 | Replay statement executed by the Reports suite on PostgreSQL | Works for a transport failure. The sections about Kafka in QA were only read |
| [Private database access](hm-56-private-database-access.md) | Codex | Claude, 2026-12-30 | Read against its Terraform code | Matches: no inbound rule, no public address, fixed host and port, QA only. **Never executed**: it needs a profile other than `LabInstanceProfile` |
| [Certificate operations](hm-45-domain-certificate-operations.md) | Codex | Claude, 2026-12-30 | Read, and the check command was opened | The procedure is usable. Its hosts, dates and execute-api address describe the account of 2026-12-12 and must be read again in the current one |
| [Ephemeral QA](ephemeral-qa.md) | Claude | **Pending** | Its author executed it in AWS on 2026-12-24 | Needs another reviewer |
| [Reconstruction validation](hm-57-reconstruction-validation.md) | Claude | **Pending** | Same | Needs another reviewer |

## Technical review of the two pending runbooks

Codex reviewed the documentation and its repository references at `3cd553a`. This was a static review. The reviewer previously contributed to HM-57 teardown safeguards, so this review is not the independent acceptance of those safeguards or owner sign-off.

| Runbook | Finding | Documentation correction or evidence required |
|---|---|---|
| Ephemeral QA | The opening status predated the real session 2B teardown. Its fixed database count described the historical topology. | Link the measured execution, describe which stores the PostgreSQL check covers, and keep writers off if the comparison fails. |
| Ephemeral QA | Teardown ordering documents task shutdown, database session checks, a restore rehearsal, and remote checksum/version checks before destructive steps. | Retain the run output for each new cycle. An incomplete task response, unverifiable backup, or unexpected plan is a stop condition. |
| Reconstruction validation | Historical executions and revised limits can be mistaken for qualifying cycles. | Keep the historical result and link the current procedure. Record elapsed time from the first attempt and every failed or interrupted attempt. |
| Both | Completeness depends on retained evidence for external stores and runtime health. | Link backup IDs, per-store verification, sealed digests, target health, smoke results and timestamps from the actual session. Independent review and owner decisions remain pending. |

## Checks of all the documents

- Dropped technologies (Aurora MySQL, TimescaleDB, DynamoDB, Qdrant, Neo4j): none is part of the current architecture. The only match is "RDS Aurora", which [ADR 0006](adr/0006-persistent-data-infrastructure.md) names as a rejected option.
- Relative links: every target exists.
- The ATAM and QuaDAI sections are not in this repository, so they were not reviewed.
