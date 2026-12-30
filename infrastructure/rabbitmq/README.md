# HM-53 — Local asynchronous processing

RabbitMQ carries external publication jobs. Kafka remains the Reports domain-event backbone, including the native-report feed that HM-72 needs. Supabase with pgvector belongs to HM-72. The final publication policy allows automatic publication only after validation, with exceptional cases routed to ADMIN. Production integration and HM-54 contract approval are outside this local topology delivery.

## Local broker

From this directory, run:

```sh
docker compose up -d --wait
python topology.py | docker compose exec -T rabbitmq sh -c 'cat > /tmp/hm53.json'
docker compose exec -T rabbitmq rabbitmqctl import_definitions /tmp/hm53.json
docker compose exec -T rabbitmq rabbitmqctl list_queues --formatter=json name messages_ready messages_unacknowledged
```

The Compose broker has no published ports and uses an internal network. Attach authorized local workers to that network, or run a local test client in the broker network namespace using loopback. Use a fresh project for the integration test. The network has no internet access, so install Pika before the client joins it. Run `test_broker.py` with Pika installed and `AMQP_URL` pointing to the disposable local broker. The tests exercise actual RabbitMQ confirms, delays, manual acknowledgements, on-disk deduplication, and successful and rejected dead-letter replay. The single local quorum member does not establish availability guarantees.

## Provisional routing under namespace local

| Publisher | Work exchange / key | Consumer |
|---|---|---|
| Scheduler | `local.work:scrape.requested` | Scraper |
| Scraper transactional outbox | `local.work:post.collected` | Enrichment |
| Enrichment | `local.work:post.enriched` | Deduplication |
| Deduplication | `local.work:post.assessed` | Reports |
| Organization scheduler | `local.work:organization.batch.requested` | Organization batch worker |

Each stage has a work queue, a retry queue that dead-letters back to work, and a terminal DLQ. Enrichment has a separate daily-quota wait queue. Set `EVENT_EXCHANGE=local.work`, `EVENT_ROUTING_KEY=post.collected`, `ENRICHMENT_QUEUE=local.enrichment.work`, `RETRY_ROUTE=local.delay:enrichment.retry`, `WAIT_ROUTE=local.delay:enrichment.wait`, `DEAD_LETTER_ROUTE=local.dead:enrichment` and `ENRICHED_ROUTE=local.work:post.enriched` when wiring the existing adapters locally. Binding names are provisional. Agree on the final names, schema versions, and the `post.assessed` adapter with Claude before enabling real traffic.

### Contract handoff for Claude

The topology follows the published HM-59/HM-60 handoff and the HM-72 post.assessed draft at 006b455. HM-54 should confirm envelope versions and event names. The post.assessed consumer must retain the latest revision of each postId, ignore stale revisions, and never use eligibleAction as authorization to publish. Treat recommendation=REVIEW as moderation input. Agree which native Kafka event versions and image references HM-72 can consume and ensure an imported publication does not trigger a re-ingestion loop. No schema or application consumer is changed here.

Consumers commit their inbox marker and business state atomically and acknowledge afterward. Producers confirm mandatory persistent sends before marking transactional outbox records sent. Confirm retry and DLQ publications before acknowledging the original. Use stable message IDs, correlation IDs, idempotency keys and sanitized reason codes. Carry S3 image references and checksums, never image bytes or expiring credentials. Retain image objects through the approved redrive window.

The retry helper uses increasing delays of 10, 30, 90, 270 and 900 seconds, with a five-attempt maximum. Permanent failures go directly to the DLQ. The broker's delivery limit caps unacknowledged redelivery, independently of application retries. Avoid requeue loops. Separate the longer quota delay from short retries. Mixed expiration times can wait behind messages at the head of the same delay queue.

## Operations

- Monitor ready and unacknowledged depth per queue, including `.retry`, `.wait` and `.dlq`. Alert on any non-empty DLQ. Use private metrics collection in QA and verify alert delivery before activation.
- Inspect class, reason, correlation and approved message ID in a restricted broker session. Keep payloads out of logs. Replay only after the cause is corrected. Run `python redrive.py --namespace local --stage enrichment --message-id REVIEWED_ID` with approved credentials in the process environment. The operator selects the reviewed queue head. The original is acknowledged only after the new publication is confirmed. Redelivery can occur and the stable idempotency key must survive replay.
- Purge is irreversible. After separate approval and preservation of required evidence, purge only the exact terminal queue using `rabbitmqctl purge_queue QUEUE`. Never purge a work or delay queue to recover a release.
- QA requires private broker networking, validated TLS and a trusted CA, distinct scoped users from the secret store, queue metrics and alerts, and an integration run against the real adapters. The local Compose stack does not provision QA. Do not activate automatic publication until the agreed validation and moderation policies pass.