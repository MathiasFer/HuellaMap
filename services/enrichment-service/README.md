# Enrichment Service (HM-60)

Turns a collected post into a record with type, species, sex, size, colors, age, place and description. Each field has a value, a source, a
confidence and its evidence. What the post does not say stays unknown.

Input: [`post.collected`](../../contracts/events/scraper/README.md). Output: [`post.enriched`](../../contracts/events/enrichment/README.md). Both are drafts.
It does not write to Reports: deduplication (HM-72) and the publication policy of Reports come first. It does not create embeddings.

## Rules

- **Relevance:** only a clear "not about an animal" (confidence of 0.7 or more) rejects a post. A doubt goes to review.
- **Review:** a post is `NEEDS_REVIEW` when its type or species are unknown or below 0.7, when the photo contradicts the text, when its relevance is
  doubtful or when its text was cut. The reasons are stored.
- **Evidence:** the text model must quote the post. Without a real quote the value becomes unknown. A place must be written in the post. A description cannot
  add numbers or proper names.
- **Photos** only give species, size and colors, and only when the text does not say them.
- **Same content, same model, same instructions:** the stored analysis is reused, for 90 days. Only exact content: similar posts belong to HM-72.
- **Failures:** an invalid answer stores nothing. Five attempts, then the dead-letter queue. The daily limit waits for the next UTC day without using an attempt.
- **Idempotency:** one record and one event for each post, also when a worker dies in the middle.
- A text with a phone, an email or a link is rejected before it reaches the model. The whole text is not stored, only the quotes.

## Run

```
docker compose up -d --build        # worker, API in http://localhost:8100/docs, MongoDB, RabbitMQ and S3
```

It starts with `local-rules`, which knows a few words and sends everything to review. It is not a model. For Groq set `ENRICHMENT_MODEL_PROVIDER=groq` and
`LOCAL_GROQ_API_KEY` in the environment: **the sanitized texts and photos are then sent to that company.**

| Variable | Use |
|---|---|
| `MODEL_PROVIDER` | `groq` or `local-rules`. No default |
| `GROQ_API_KEY`, `GROQ_TEXT_MODEL`, `GROQ_VISION_MODEL` | The models are by default the one of Reports |
| `DAILY_MODEL_CALLS`, `MAX_ATTEMPTS`, `MODEL_TIMEOUT_SECONDS` | 200, 5 and 20 |
| `MONGODB_URL`, `MONGODB_DATABASE`, `S3_BUCKET`, `S3_ENDPOINT_URL` | Storage |
| `RABBITMQ_URL`, `ENRICHMENT_QUEUE`, `*_ROUTE` | No default: see the [handoff](../../docs/hm-59-hm-60-messaging-handoff.md) |
| `OIDC_ISSUER_URI`, `OIDC_JWKS_URI`, `OIDC_AUDIENCE` | Session of the API. Only `ADMIN` reads the records. The audience `enrichment-service` does not exist in Keycloak yet |

## Tests

```
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[test]"
.venv/Scripts/python -m pytest                        # without network or services

docker compose up -d --wait database broker storage
ENRICHMENT_INTEGRATION=1 .venv/Scripts/python -m pytest tests/test_integration.py
```

The model is always a mock: the tests prove the rules above, **not how well a real model reads posts, and no call to Groq has been made yet**. CI does not run
them until HM-58.
