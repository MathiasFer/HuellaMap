# External reports: from a post to Reports

**Decisions of the owner, 2026-12-29. The scope of the change in Reports is still a proposal and nothing of it is implemented.** It needs its own issue.
This replaces the draft of 2026-12-28, where every post needed the approval of a person.

## Decided

| Topic | Decision |
|---|---|
| Automatic publication | A valid, confidently classified and non-duplicate post is published without a person, **once the policy is validated and enabled. It is disabled by default** |
| Moderation by `ADMIN` | Only exceptions: uncertain classification, suspected duplicate, contradictory data, privacy concern and other special cases |
| Processing table | Reports keeps every candidate with its result: automatic approval, manual review or rejection |
| Photographs | Stored and shown through controlled S3 delivery, only when they are authorized and their privacy was reviewed |
| Attribution | The report shows Facebook as its source, with the link to the original publication |
| Contact | HuellaMap shows no contact data. It sends the reader to the original publication |
| Unknown data | An explicit unknown value. Nothing is invented |

## Flow

1. Scraper → `post.collected` → Enrichment → `post.enriched` → Deduplication (HM-72) → `post.assessed`, by RabbitMQ.
2. Reports receives the candidate with its assessment and stores it. The key is `postId`.
3. Reports applies the publication policy. Its result is one of these:

| Result | When |
|---|---|
| Published | Every condition of the policy is true and the policy is enabled |
| Added as a source of an existing report | Confirmed duplicate. No second report is created |
| Pending review | Any exception, or the policy is disabled |
| Rejected | By a moderator, with a reason from a closed list |

4. A publication creates the report, its provenance, its history and its `ReportCreated` event in one transaction. Kafka and its consumers do not change.

A FOUND or SIGHTED post that matches a LOST report is a **related incident**. It is published or reviewed as its own report, never discarded.

## Conditions for automatic publication

All of them: policy enabled; `READY` from Enrichment; the assessment is new or related, without uncertain matches; type, species, date and a place that can be put on the map;
no contact data in any text; a source with a valid authorization. A photo that is not approved does not stop the report: the report is published without it.

Before enabling it, on labelled data that was not used to choose the thresholds:

| Criterion | Proposed minimum |
|---|---|
| Labelled real posts, sanitized and reviewed by a person | 200, with at least 30 of each type |
| Type and species both correct, among those that would be published | 97% |
| Published posts that are not about a real case | 1% or less |
| Duplicates that would be published as a second report | 2% or less |
| Reports with personal data | 0 |

Then a trial period where the policy only records what it would do, and a person compares. The thresholds and the minimums are a proposal.

## Work in Reports, if the scope is approved

- **Data:** table `external_candidate` (state, content checksum, assessment, policy version, reasons, moderator); table `report_source` with one or more links per
  report; optional `confidence` in the provenance. Only additions.
- **Unknown values:** `size`, `age_range`, `colors` and `location` are required today, and events v2 and the clients depend on it. They need explicit unknown values without
  breaking the consumers. This is the largest risk of the change.
- **Place:** Enrichment gives a place in words. A report needs coordinates: use the geocoding that Reports already has, with an accuracy that matches the place, and review when it is ambiguous.
- **Repetition:** same `postId` and content: same answer. Same `postId` and other content: 409. Two attempts at once create one report.
- **Owner:** a service account. The author of the post is never stored.
- **Photographs:** a copy in the bucket of Reports, with the signed delivery that already exists. **Nothing today checks faces, plates or phone numbers inside a photo**, so until that
  exists each photo needs a person.
- **Removal:** when someone asks, delete the report, its photos and its candidate, and keep only `postId` so that it does not return.
- **Access:** the queue or the service that delivers has its own role. Every new path needs an explicit rule, because today any user reaches a path without one.
- **Clients:** source label, "Ver publicación original" instead of the contact, and the review screen.

## Still open

1. Who delivers the candidate. HM-72 must not write to Reports. Recommendation: Reports consumes `post.assessed` from RabbitMQ, so no service needs a credential of Reports.
2. What "authorized" means for a photo. A public post does not give permission to copy its photos. Recommendation: the authorization of each source must say it.
3. The original link of a **profile** names a person, so the Scraper keeps the link of the group where it was shared. The reader still arrives at the publication.
