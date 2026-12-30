# organization.batch.requested: work of the Organization Service

**Draft of 2026-12-30 for HM-54 (#192) and HM-71 (#209). Not approved.** HM-54 owns the final schema and HM-53 (#191) the names of
exchanges, queues and routing keys. The service takes them from its configuration.

The Organization Service sends it and also consumes it, to create the reports of a batch. It uses the envelope of [Reports](../reports/README.md).

| Field | Meaning |
|---|---|
| `batchId`, `aggregateId`, `correlationId` | The batch. It is unique together with `organizationId` |
| `delivery` | Number of the attempt. A message with an old number is ignored |

- It has no names, files, rows or permissions. The consumer reads them again from its database, so a message cannot act for another organization.
- Repeating it is safe: finished rows are skipped, and the key of a row never changes.
- An invalid message goes to the dead-letter queue. Temporary failures are not: the database schedules the next attempt.
- RabbitMQ properties: `message_id` is `eventId`, `type` is `eventType`, and the header `idempotency-key` is `organizationId/batchId/delivery`.
