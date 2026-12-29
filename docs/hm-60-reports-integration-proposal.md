# Proposal: deliver enriched posts to Reports

**Draft of 2026-12-29 for the owner. Nothing of it is implemented and Reports has not changed.** Issue: HM-60 (#198).

## Recommendation

Reports receives each post as a **candidate**, in its own table, and never as a report. An administrator reviews it. Only an approval creates a
normal report.

This keeps the required columns, the v2 events, Search and Analytics as they are, because a candidate is not a report and produces no event.

| Alternative | Why not |
|---|---|
| `POST /api/reports` as it is | Publishes at once, records every field as `USER`, loses the confidence, forces values that nobody knows, and a retry can duplicate |
| A new `PENDING` status in `reports` | Needs optional columns and touches every query, the events and both projections. One forgotten filter would publish unreviewed data |
| Enrichment keeps the candidates and calls Reports after the approval | Moves moderation of reports outside the service that owns them |

## Flow

1. Enrichment publishes `post.enriched`. Deduplication (HM-72) looks for similar posts and reports, and publishes its result.
2. The candidate, with its possible duplicates, reaches Reports with `PUT /api/reports/candidates/{postId}` and a service token. **Who sends it is an open
   question**: see the end.
3. Reports validates it and stores it as `PENDING`.
4. An administrator lists the candidates, opens the original link, corrects or completes the fields, and approves or rejects.
5. The approval creates the report, its provenance, its history and its `ReportCreated` event in one transaction.

| Endpoint | Role |
|---|---|
| `PUT /api/reports/candidates/{postId}` | New role `ENRICHMENT`, only for the service. It gives access to nothing else |
| `GET /api/reports/candidates`, `GET /api/reports/candidates/{postId}` | `ADMIN` |
| `POST /api/reports/candidates/{postId}/approve` and `/reject` | `ADMIN` |

`SecurityConfig` only recognizes USER, ADMIN and ORGANIZATION today, and any authenticated user can reach an endpoint without its own rule. The new
paths need explicit rules and negative tests.

## Decisions by topic

### Source attribution

- The candidate keeps the source name, the original link and the date of the post. The approved report keeps a reference to its candidate.
- The public report shows "Publicación externa" with the link, so nobody thinks that a user of HuellaMap wrote it. This adds one optional object to
  the public response, whose schema rejects unknown fields today: the OpenAPI document and the web change together.
- The owner of the report is the service account. The moderator is the actor in the history. The author of the post is never recorded.
- The event does not change at first. Search and Analytics would see a normal report.

### Field confidence

- Each field arrives as `{value, source, confidence, evidence}`, where the evidence is a short quote of the sanitized post or "photo", and the candidate keeps it unchanged.
- On approval, `report_field_provenance` receives `AI_SUGGESTION` for the values accepted and `USER` for those that the moderator wrote. Both already
  exist in its constraint. Only an optional `confidence` column is new.
- Confidence is shown to the moderator, never to the public. **It is what the model says about itself, not a measured probability**, so it cannot approve anything.

### Unknown values

- In a candidate, unknown is `null` with the source `NONE`. It is never `OTHER`, a guess or an empty text.
- `type` and `species` are required to approve. If the moderator cannot tell, the candidate is rejected.
- `sex` becomes the existing `UNKNOWN`. For `size`, `ageRange` and `colors` the moderator can choose "Sin especificar", stored with the source `SYSTEM`.
- The place fills `locality` only. No coordinates are calculated from a text; the moderator can set them.
- Enrichment proposes a short description and drops it when it adds a number or a proper name that the post does not have. The moderator edits it, or
  writes it when it is unknown.

### Idempotency

| Case | Response |
|---|---|
| New `postId` | 201 |
| Same `postId` and same content, in any state | 200 with the current state. Nothing changes |
| Same `postId` and different content | 409. The first one stays |

- The primary key is `postId`, and the comparison uses a checksum of the canonical content, which survives the deletion of the content. A retry after
  a lost answer is therefore safe.
- Approval changes `PENDING` in the same transaction that creates the report. A second click finds it approved and returns the same report.
- Two different posts about one animal are the work of HM-72 (#210). Its result is information for the moderator and never merges anything.

### Personal data

- Reports rejects unknown fields, and phones, emails or links in any text except the source link, although Scraper and Enrichment already check it.
- The whole text of the post is not sent, only the quotes. The moderator reads it at the original link, which may itself show who wrote it.
- Rejected or expired candidates lose their content and link. Only `postId`, the checksum, the state and the date remain, so the same post does not come back.
- Proposed retention: 30 days pending, then expired. An administrator can delete a candidate and its report when someone asks for it.

### Moderation

- Nothing is published automatically, whatever its confidence. Rejections need a reason from a closed list: not relevant, wrong data, personal data,
  duplicated or source removed.
- States: `PENDING` to `APPROVED`, `REJECTED` or `EXPIRED`. No state goes back.
- **Photos are not copied in the first version**: their author has not agreed to publish them here. The moderator sees them at the link.

## Work in Reports, if approved

1. Migration V9: table `report_candidate`, optional `candidate_id` in `reports`, optional `confidence` in `report_field_provenance`. Only additions.
2. Role `ENRICHMENT` and a Keycloak service client with the audience of Reports. It is a new credential, so it needs its own authorization.
3. Endpoints, OpenAPI and tests: each role, repeated and concurrent deliveries, double approval, unknown values, contact data, and that a candidate never
   appears in the public list, the events or the projections.
4. A screen to moderate in the web, in Spanish. Without it approval works only through the API.

It should have its own issue and branch, separate from HM-60. Until then the chain ends in `post.enriched`.

## Decisions needed from the owner

| # | Question | Recommendation |
|---|---|---|
| 1 | A separate table of candidates? | Yes |
| 2 | Can anything be published without a person? | No |
| 3 | Copy photos? | No, only the link |
| 4 | "Sin especificar" for size, age and colors? | Yes. Type and species stay required |
| 5 | How long can a candidate wait? | 30 days |
| 6 | Who moderates? | Only `ADMIN`; organizations later |
| 7 | Which issue owns the change in Reports? | A new one |

New question, created by the deduplication stage: **who sends the candidate to Reports?** #210 says that Deduplication makes no write to Reports, and #198
says that Enrichment delivers through the official API. Recommendation: Enrichment waits for the result of Deduplication and then sends it. Both
issues stay true and only one service has the credential.
