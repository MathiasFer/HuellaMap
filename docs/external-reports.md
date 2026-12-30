# HM-80 External reports and exceptional moderation

Reports receives `post.assessed` from Deduplication and decides what happens with each external post. Reports is the only owner of reports.

**Everything is off by default.** Without `EXTERNAL_INGESTION_ENABLED` no message is read, and without the approval of the owner no post is
published automatically.

## What happens with a post

1. The message is validated with the schema of `contracts/events/deduplication`. An invalid one goes to the dead-letter queue, with the broken
   rule and never the content.
2. The post is stored with its state. A higher `revision` replaces the previous one; an equal or lower one is ignored.
3. Reports applies its own policy, and one doubt is enough for a review. The result is stored also while publication is disabled, to measure it.
4. Only the exceptional posts wait for an `ADMIN`. The others stay `PENDING`, without publishing.

| State | Meaning |
| --- | --- |
| `PENDING` | Not published. `needsReview` says whether a person must look at it |
| `PUBLISHED` | It has its own report |
| `SOURCE_ADDED` | It repeated a report, and its link was added there |
| `REJECTED`, `WITHDRAWN` | Never published again. A withdrawn post also loses its content |

- **One post, one report.** Messages of a post wait for each other, and the database refuses a second report for it. State, report and event are
  stored in one transaction.
- **Duplicates.** Before adding a source, the report must exist, be open and have the same type. A contradiction is always a review.
- **Related cases.** A FOUND or SIGHTED post that resembles a LOST report is its own report, linked to the other. They are never merged.
- **A person reports a case that was already imported.** The post goes to review and nothing is merged.

## Automatic publication

It needs three things at once: `EXTERNAL_AUTO_PUBLISH_ALLOWED=true` in the deployment, which is the approval of the owner; the switch of the
`ADMIN`, which turns it off without a deployment; and that Deduplication recommends the same action that Reports calculates. `eligibleAction` is
never used. Posts that waited while it was disabled are not published when it is turned on.

**Before approving it:** agree the limits, evaluate with authorized, sanitized and independently labelled data, and compare with
`GET …/evaluation`. That endpoint only counts; it does not replace the labelled data.

## Administration

Base `/api/reports/admin/external-posts`, only `ADMIN`. The contract is in `contracts/openapi/reports-service.yaml`.

- `GET /` lists the cases that need a person, and `GET /{postId}` adds the decisions.
- `POST /{postId}/decisions` with `PUBLISH`, `ADD_SOURCE`, `LINK`, `REJECT`, `WITHDRAW` or `KEEP`. It needs the `revision` that was read and a
  note. It stores who, when and why.
- `GET` and `PUT /settings` is the switch.

## Privacy

- No phone, email or link in the text: a post that seems to have them is a review, and nobody can publish it without correcting it.
- Names of profiles, quotes and photo references are not stored. The link to the original is, because contact happens there. **The address of a
  publication in a profile can include the user name.**
- **External photos are never shown.** What makes a photo "authorized" is still a decision of the owner.
- Unknown values say "No especificado". A report without a known place has no point on the map, and a known one is labelled as approximate.
- The owner of these reports is a technical identifier that no account has, so only an `ADMIN` can edit or close them.

## Events

Kafka events keep version 2 and add the optional `payload.origin` with the `postId`. Search, Analytics and n8n ignore it. Deduplication skips
those events, because it already knows the post. **Its reader rejects unknown fields, so deploy it before enabling publication.**

## Configuration

| Variable | Default |
| --- | --- |
| `EXTERNAL_INGESTION_ENABLED` | `false` |
| `RABBITMQ_URL` | Local broker |
| `EXTERNAL_QUEUE`, `EXTERNAL_RETRY_ROUTE`, `EXTERNAL_DEAD_LETTER_ROUTE` | None. The routes are `exchange:key`, and HM-53 owns the names |
| `EXTERNAL_AUTO_PUBLISH_ALLOWED` | `false` |
| `EXTERNAL_MINIMUM_CONFIDENCE`, `EXTERNAL_MINIMUM_RELEVANCE`, `EXTERNAL_MAXIMUM_AGE` | `0.85`, `0.9`, `30d` |

A failed message is tried 5 times, after 10, 30, 90 and 270 seconds, and keeps its `message_id` and `idempotency-key`.

## Pending

- [ ] HM-54 (#192): approval of `post.assessed` and of `payload.origin`. HM-53 (#191): final names of the queues.
- [ ] Definition of an authorized photo, and its private delivery.
- [x] HM-73 (#211): screens for the `ADMIN`.
- [ ] The source in the lists needs a change in the API. Today only the detail of a report shows it.
- [ ] HM-68 (#206): routes of the gateway, broker and variables. The HTTP API does not publish the administration routes today.
- [ ] Deduplication does not learn that an external report was closed or withdrawn.
- [ ] End to end with the real Scraper, Enrichment and Deduplication.
