# Enrichment Service (HM-60, in progress)

Turns a sanitized post into a record with type, species, sex, size, colors, age and place. Each field has a value, a source
(`SOURCE`, `AI` or `NONE`) and a confidence. What the post does not say stays unknown.

## State

| Part | State |
|---|---|
| Validation of the message, extraction, merge, retries, daily limit and idempotency | Done, with mocks |
| FastAPI and OpenAPI, RabbitMQ (HM-53), MongoDB, S3, model provider, Docker and Compose | Pending |
| Delivery to Reports | Waits for a decision: [proposal](../../docs/hm-60-reports-integration-proposal.md) |
| CI | Pending. HM-58 adds the pipelines of the new services |

The input is a [provisional contract](../../contracts/events/scraper/README.md).

## Rules

- The text model must quote the words of the post that support each value. Without a real quote the value becomes unknown. A place must be written in the post.
- A photo only gives species, size and colors, and only when the text does not say them. If the species disagree, the species is unknown and the photo is not used.
- An invalid answer of a model is retried and stores nothing. After five attempts the message goes to the dead-letter queue.
- The record is stored before the delivery, so a failed delivery does not pay for the model again. The delivery always uses the post id as its idempotency key.
- When the daily limit is reached the message waits for the next UTC day, without using an attempt.
- The text of the post is not stored. A text with a phone, an email or a link is rejected before it reaches the model.

The core returns `Done`, `Retry` or `DeadLetter`; the RabbitMQ consumer will only follow that decision.

## Tests

```
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[test]"
.venv/Scripts/python -m pytest
```

They need no network, broker or database. The 20 fixtures use a mocked model: they prove the rules above, **not how well a real model reads posts**.
