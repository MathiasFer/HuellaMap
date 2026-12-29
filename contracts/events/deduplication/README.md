# post.assessed: output of the Deduplication Service, input of Reports

**Draft of 2026-12-29 for HM-54 (#192) and HM-72 (#210). Not approved, and no service consumes it yet.** HM-54 owns the final schema and HM-53 (#191) the names of the queues.

| Field | Meaning |
|---|---|
| `postId`, `revision` | Idempotency key. A higher revision replaces the previous one. `eventId` is always the same for the pair |
| `result` | `EXACT_DUPLICATE`, `PROBABLE_DUPLICATE`, `RELATED` or `NEW` |
| `duplicateOf` | The case that already exists. Only with `EXACT_DUPLICATE`. `EXTERNAL` is the `postId` of an imported post, not a report id |
| `matches` | Up to 10, the strongest first, with score, band, signals and `conflicts`: the contradictions that stop a confirmation |
| `recommendation` | `PUBLISH`, `ADD_SOURCE` or `REVIEW`. While automatic publication is disabled it is always `REVIEW` |
| `eligibleAction` | What it would recommend if it were enabled. For measuring, **never for acting** |
| `reasons` | Why a person must look: `policy_disabled`, `suspected_duplicate`, `unknown_location`, `low_confidence`, `image_not_compared`, `contradictory_evidence`, `case_may_be_closed`, `native_report_arrived`… |
| `location` | The approximate place of the text, or null. It is never invented |
| `sources` | Every publication known for the case, with its original link. Adding them must be idempotent by `url` |
| `versions` | Rules, policy and embedding model that gave the result |
| `post` | The `post.enriched` payload, so that the consumer asks nobody for it |

- A `FOUND` or `SIGHTED` post that looks like a `LOST` report is `RELATED`: it is its own case, linked to the other. It is never discarded.
- The same text or photo is not enough for `EXACT_DUPLICATE`: type, dates, place and state of the case must agree.
- `native_report_arrived`: a person created a report after the same case was imported. If it was already published, an administrator decides. Nothing is merged.
- Messages can repeat and arrive out of order. A consumer ignores a revision that is not higher than the one it has.
