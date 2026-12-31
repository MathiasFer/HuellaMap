# ADR 0014: Messaging and storage of the external posts

## Decision

| Need | Choice |
|---|---|
| Jobs between Scraper, Enrichment, Deduplication, Reports and Organization | RabbitMQ, with a retry queue and a dead-letter queue for each stage |
| Domain events of the reports | Kafka, as before |
| Extracted data of the posts | MongoDB, only for Enrichment |
| Embeddings and assessments | PostgreSQL with pgvector in Supabase, only for Deduplication |
| Relational data of Map, Organization and Scraper | One database each in the existing RDS |

## Context

A job needs a delay, a limited number of attempts and a place for the failures. Kafka gives an ordered history for several readers, which the projections need. The fields of an extracted post change with the model that reads it.

## Consequences

- Two brokers to operate. RabbitMQ never carries report events, and Kafka never carries jobs.
- A message can arrive twice, so each consumer keeps its identifier with its result.
- Messages carry references to private images, not the images.
- Reports alone decides if a post is published. Automatic publication stays off.
- Supabase is outside AWS: a teardown does not touch it, and it needs its own backup.
