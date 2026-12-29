# RawPostScraped: input of the Enrichment Service

**Draft of 2026-12-28 for HM-54 (#192), HM-59 (#197) and HM-60 (#198). Not approved: nobody should merge code that depends on it yet.**
It uses the envelope of [Reports](../reports/README.md). HM-54 owns the final schema and its tests in CI.

## Rules

| Topic | Proposal |
|---|---|
| Transport | Scraper sends this JSON to RabbitMQ as the enrichment job. The Kafka notification can use the same body. Enrichment reads only RabbitMQ |
| Identity | `postId` is a UUID v5 of the canonical `sourceUrl`, so a second crawl gives the same one. It equals `aggregateId` and is the idempotency key |
| Redelivery | The same `eventId` and `postId`. Enrichment processes each `postId` once; edited posts are outside v1 |
| Text | Sent inside the message, already sanitized. Enrichment never reads the Scraper database |
| Images | Stored by Scraper without metadata. The message has references and checksums, never URLs or credentials. Enrichment can only read `raw-posts/` |
| Source link | HTTPS, without query or fragment. It must not contain a profile name or identifier |
| Unknown data | `postedAt` is omitted. It is never estimated |
| Personal data | Authors, contacts and comments have no field, and any extra field is rejected. The schema cannot find a name inside `text`: the Scraper sanitizer is responsible for that |
| Invalid message | Straight to the dead-letter queue, without retries. Provider failures use the retries of HM-53 |

## To agree with the Scraper Service

1. How the canonical `sourceUrl` is made, and the UUID namespace.
2. Who deletes the images, and when. They must outlive the retries and the dead-letter queue.
3. Exchange, queue and routing key names, which belong to HM-53 (#191).
4. A shared fixture of 20 sanitized posts, including posts without images, without text and unrelated to animals.

## Output gaps in Reports

`POST /api/reports` cannot meet the criteria of HM-60 today. These need a decision by the owner before the delivery is written:

| Gap | Effect |
|---|---|
| `size`, `ageRange`, `colors` and `description` are required, and `species` has no unknown value | Contradicts "unknown stays unknown" |
| Every field is stored with the source `USER`, and there is no confidence | Provenance and confidence would be lost |
| There is no idempotency key | A timeout after Reports saves can create a second report |
| A report is published at once | An AI error would be public without review |
| There is no reference to the source post | The report could not link to the original |
