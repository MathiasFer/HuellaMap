# Deduplication Service (HM-72)

Compares each enriched post with the reports of HuellaMap and with the posts that were already imported. It owns the embeddings. It proposes: it never
creates, merges or changes a report.

Input: [`post.enriched`](../../contracts/events/enrichment/README.md) from RabbitMQ and the existing [report events](../../contracts/events/reports) from Kafka,
only as a reader. Output: [`post.assessed`](../../contracts/events/deduplication/README.md), a draft.

## Rules

| Result | When |
|---|---|
| `EXACT_DUPLICATE` | Same type, and the same text, the same photo, or a photo that looks the same with a text that supports it. No contradiction, and the case is open |
| `PROBABLE_DUPLICATE` | Similar text, characteristics, date and place, or strong evidence with a contradiction. **A person decides** |
| `RELATED` | A lost animal and a found or seen one that can be the same. Two cases, linked |
| `NEW` | Nothing similar |

- A similar meaning alone never confirms anything: with this model two different dogs can be more similar than one dog described twice.
- A photo used by three separate cases is a template and is not evidence.
- Automatic publication is **disabled** unless `AUTO_PUBLICATION_ENABLED=true`.
- Search and store are one step under a lock, so equal posts at the same time give one new case. A repeated message gives the same assessment.
- A native report that arrives after its imported copy produces a new revision with a warning.
- Reports are applied by version. A closed one loses its text and place, and a removed one also its photos, vector and characteristics.

## Embeddings

`paraphrase-multilingual-MiniLM-L12-v2`, 384 dimensions, on this machine and inside the image: no text leaves it and no call is paid. To change it, run
`reindex` with the new `EMBEDDING_MODEL`. The vectors are built beside the active ones and the change happens when none is missing. Workers with the other
model wait. Two models are never compared.

## Database

PostgreSQL with pgvector, private schema `dedup`. For Supabase: `migrate` with the direct connection, and the services through the transaction pooler. There are no
prepared statements or session locks, the extension lives in `extensions`, and the roles of the HTTP API have no access. This was tested with a local PostgreSQL,
PgBouncer and equal roles, **not with a real Supabase project**.

## First index

The first run reads the Kafka topic from the beginning. For the reports that Kafka no longer has, an administrator enables and runs the backfill that Reports already
has (`/api/reports/admin/backfills`), whose snapshots arrive through the same topic. Reports needs no change.

## Run

```
docker compose up -d --build        # API in http://localhost:8101/docs
```

| Variable | Use |
|---|---|
| `DATABASE_URL`, `RABBITMQ_URL`, `S3_BUCKET`, `S3_ENDPOINT_URL` | Storage and broker |
| `DEDUPLICATION_QUEUE`, `ASSESSED_ROUTE`, `RETRY_ROUTE`, `DEAD_LETTER_ROUTE` | No default: HM-53 gives the names. A route is `exchange:key` |
| `KAFKA_BOOTSTRAP_SERVERS`, `REPORTS_KAFKA_TOPIC`, `KAFKA_GROUP_ID`, `KAFKA_SECURITY_PROTOCOL`, `KAFKA_SSL_*_FILE` | The group is `deduplication-service` by default |
| `REPORTS_API_URL`, `REPORTS_IMAGE_HOSTS`, `GEOCODING_CONTEXT` | Public photos and place search of Reports. Without the URL there are no report photos and every place is unknown |
| `AUTO_PUBLICATION_ENABLED`, `EMBEDDING_MODEL` | `false`, and the model above |
| `OIDC_ISSUER_URI`, `OIDC_JWKS_URI`, `OIDC_AUDIENCE` | Session of the API, only `ADMIN`. The audience `deduplication-service` does not exist in Keycloak yet |

Commands: `posts`, `reports`, `migrate`, `reindex` and `forget` (deletes reports closed more than 120 days ago).

## Tests and evaluation

```
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[test]"
.venv/Scripts/python -m pytest                        # without network or services
.venv/Scripts/python -m dedup.evaluate tests/fixtures/cases.json      # with the real model, which it downloads; --sweep compares thresholds

docker compose up -d --wait database pooler broker kafka
DEDUPLICATION_INTEGRATION=1 .venv/Scripts/python -m pytest
```

`cases.json` has 24 known cases and 84 invented posts: exact copies, other words, related, uncertain, different animals that look alike, and irrelevant.
Irrelevant posts stop in Enrichment, so the evaluation leaves out those 6. The thresholds were chosen on one half. Result on 2026-12-29, rules version 1:

| | Calibration | Validation |
|---|---|---|
| Repeated cases noticed | 14 of 14 | 14 of 14 |
| Repeated cases that would be published again | 0 | 0 |
| Sources added to a wrong case | 0 | 0 |
| Different cases in the strong band | 1 of 25 | 0 of 25 |
| Different cases that would go to a person | 5 of 25 | 4 of 25 |

**This is not enough to enable automatic publication.** The posts are invented, by the same author as the rules, the photos are drawings, the
characteristics are given without errors of the model of Enrichment, and the validation half was seen more than once while a mistake in the score was corrected.
It needs real posts, sanitized and labelled by a person. CI does not run these tests until HM-58.
