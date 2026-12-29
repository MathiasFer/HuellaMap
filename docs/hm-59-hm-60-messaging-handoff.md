# Handoff to Codex: messages of the Scraper and Enrichment

**2026-12-29. For HM-53 (#191), HM-54 (#192) and HM-68 (#206).** Nothing here fixes a schema or a name. The code takes every exchange, queue and
routing key from the environment, has no default for them and never declares them.

## Flow

Scraper → `post.collected` → Enrichment → `post.enriched` → Deduplication (HM-72) → review by a person → Reports. All of it by RabbitMQ. Kafka stays only for
the domain events of Reports.

## For HM-54

Two drafts with schema: [`post.collected`](../contracts/events/scraper/README.md) and [`post.enriched`](../contracts/events/enrichment/README.md). They use the envelope
of HM-41, and replace the draft `RawPostScraped` published in #192 and #197. The tests of each service validate against these files, so a change of the
schema fails there. To decide: the style of `eventType` (`post.collected` or `PostCollected`), and the final schemas.

## For HM-53

| The code needs | Where it is configured |
|---|---|
| A destination for `post.collected` | Scraper: `EVENT_EXCHANGE`, `EVENT_ROUTING_KEY` |
| The work queue of Enrichment | `ENRICHMENT_QUEUE` |
| A queue for retries of 10 to 900 seconds, that returns to the work queue | `RETRY_ROUTE` as `exchange:key` |
| **Another** queue for waits of up to 24 hours (daily limit of the model), that returns to the work queue | `WAIT_ROUTE` |
| A dead-letter queue | `DEAD_LETTER_ROUTE` |
| A destination for `post.enriched` | `ENRICHED_ROUTE` |

- The two waiting queues are separate because the delay is the `expiration` of each message, and RabbitMQ only looks at the first one of a queue.
- Headers used today: `idempotency-key` in events, and `x-attempt` and `x-failure-reason` in retries and dead letters. The reason never has content of the post.
- Every message is persistent, confirmed and `mandatory`. A message without a queue is an error, not a loss.
- A replay of a dead letter must remove `x-attempt`, or it goes back after one failure.
- `services/enrichment-service/dev/topology.py` creates queues with the prefix `local`, only for tests. It is an example, not a proposal of names.

## For HM-68

- Scraper: a scheduled ECS Fargate task, its PostgreSQL, the bucket and the session as a secret file. Enrichment: a worker, an API and its MongoDB.
- Enrichment only reads `raw-posts/`. The images must outlive the retries and the dead letters.
- The permissions and the filter of the image Lambda are in the README of the Scraper. It is not deployed.
