# ADR 0016: External posts are collected on demand

## Decision

Only an administrator starts a collection. There is no schedule. One collection runs at a time, it covers at most the last 36 hours, and it continues from the last completed point of each source, with 15 minutes of overlap. No post before December 28, 2026 is collected.

## Context

QA does not run all day, so a daily schedule would miss most of its executions. A collector that runs alone also keeps insisting when the source refuses it.

## Consequences

- The checkpoints are in PostgreSQL and are part of the backup, so a reconstruction continues where the last collection ended.
- A gap longer than 36 hours without a collection is not recovered.
- **The source can refuse the collection.** On 2026-12-31 Facebook ended the session in the first run. The project does not evade that control: collection waits for a permitted source, and the rest of the flow was checked with historical posts.
- Automatic publication stays off ([ADR 0014](0014-external-posts-messaging-and-storage.md)).

Procedure: [QA integration](../hm-68-qa-integration.md).
