# post.enriched: output of the Enrichment Service, input of Deduplication

**Draft of 2026-12-29 for HM-54 (#192), HM-60 (#198) and HM-72 (#210). Not approved.** HM-54 owns the final schema.

| Field | Meaning |
|---|---|
| `postId`, `correlationId`, `source`, `sourceUrl`, `sharedIn`, `postedAt`, `images` | As in [`post.collected`](../scraper/README.md) |
| `eventId` | Always the same for a post, so a second publication is the same event |
| `status` | `READY`, or `NEEDS_REVIEW` with its `reviewReasons`. **Neither is an approval.** An irrelevant post produces no event |
| `relevance` | The answer of the model and its confidence |
| `animal` | Each field is `{value, source, confidence, evidence}`. Unknown is `{null, "NONE", 0, null}` |
| `textHash` | SHA-256 of the sanitized text without hidden-data marks, accents, case or signs, with its words separated by one space. Null under 40 characters |
| `models` | Provider, models and version of the instructions |

- The confidence is what the model says about itself, not a measured probability.
- There are no embeddings. **#210 still expects them from Enrichment; the decision of 2026-12-29 gives them to HM-72**, which builds them from this event.
- Nothing enters Reports from this event. Deduplication comes first, and then the publication policy of Reports, which is disabled by default.
