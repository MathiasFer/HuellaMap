# post.collected: output of the Scraper, input of the Enrichment Service

**Draft of 2026-12-29 for HM-54 (#192), HM-59 (#197) and HM-60 (#198). Not approved.** HM-54 owns the final schema. It replaces the
draft `RawPostScraped` of 2026-12-28. Codex decides the names of exchanges, queues and routing keys in HM-53 (#191).

It uses the envelope of [Reports](../reports/README.md). Scraper sends one event for each original post, when none of its images can still arrive.

| Field | Meaning |
|---|---|
| `postId`, `aggregateId` | The same UUID. It is stable for one original, whoever shares it, and it is the idempotency key |
| `eventId` | The outbox row. A redelivery repeats it |
| `correlationId` | The run of the scraper |
| `source` | Where the original was published. `monitored` says if it is one of our sources. A profile has no name |
| `sourceUrl` | Link to the original. For a profile, link to the group where it was shared, because the link of a profile names its owner |
| `sharedIn` | Known shares when the event was made, at most 20. Later shares stay in the database of the scraper |
| `postedAt` | Date of the original. When the platform does not give it, date of the first share |
| `text` | Sanitized, at most 5000 characters. `textTruncated` says if it was cut |
| `images` | At most five clean JPEG files, without metadata. `imageCount` is how many the post had |
| `sanitizer.redacted` | Kinds of data that were hidden, never their values |

- The body never has URLs of images, credentials, authors or comments, and any other field is invalid.
- An invalid message goes to the dead-letter queue without retries.
- **The sanitizer cannot find every name, nor text inside a photo.** Consumers must not publish anything without a review.
- RabbitMQ properties: `message_id` is `eventId`, `type` is `eventType`, `correlation_id`, and the header `idempotency-key` is `postId`.

## To agree

| With | Question |
|---|---|
| HM-54 | The name `post.collected` (Reports uses `ReportCreated`), and this schema |
| HM-53 | Exchange, routing key, retry path and how long the dead-letter queue keeps a message |
| HM-68 | Bucket, permissions (Enrichment only reads `raw-posts/`) and when the images are deleted. They must outlive the retries |
| HM-69 | Whether an edited post or a new share needs its own event. v1 has none |
