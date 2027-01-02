# ADR 0015: QA is destroyed between sessions

## Decision

QA exists only during a work session of AWS Academy. Its resources are in two Terraform states: `clean-persistent` (network, registries, certificate, buckets, parameters and the data volume) is never destroyed, and `clean-platform` (services, load balancers, hosts, RDS) is destroyed by `down` and rebuilt by `up`.

## Context

The laboratory has a credit of USD 50 and sessions of four hours. By 2026-12-24 the previous account had used USD 43. Stopping the services is not enough: the load balancers still cost money, and AWS starts a stopped RDS again after seven days.

## Consequences

- `down` refuses to destroy without a backup that was restored and compared row by row ([ADR 0013](0013-backup-storage.md)).
- A reconstruction uses only the images of the sealed release. An older or different candidate is refused.
- QA is not available outside a session, so its workflows are frozen and its checks are made in one window.
- The last 85 minutes of each session are reserved for the teardown.
- The limits are 45 minutes for `up` and 35 for `down`. Two consecutive cycles must prove them (#195).

Procedure: [ephemeral QA](../ephemeral-qa.md).
