# HM-48 consolidated Git delivery audit

Scope is Git and workflow evidence for [HM-48 / #73](https://github.com/MathiasFer/HuellaMap/issues/73). HM-47 is controlled outbox activation. The audit checkout is based on `origin/feature/HM-48-git-delivery-by-commits` at `e949d0f`, identical to the inspected `origin/dev`.

## Delivery and traceability

All merges below are ancestors of `origin/dev`. GitHub links the corresponding issue to each PR. Dates are UTC. File counts use Git against the merge's first parent. GitHub's file preview can cap the reported list at 100. No independent GitHub approval or Sprint 2 release manifest allocation was verified for these rows. The latest successful QA run found was [46753490238](https://github.com/MathiasFer/HuellaMap/actions/runs/46753490238) at `df6182f`, before HM-36 entered dev. The existing HM-36 QA handoff separately records the operational cutovers.

| Block | Issue | PR and merge | Merged UTC | Files / commits | Integration dependency |
|---|---:|---|---|---:|---|
| HM-36 ECS, RDS, gateway and recovery | #50 | [#63](https://github.com/MathiasFer/HuellaMap/pull/63) `e131c9e` | 2026-12-11 23:01 | 130 / 1 | Adapt selective deployment and broker lifecycle in HM-37 |
| HM-39 Search | #64 | [#75](https://github.com/MathiasFer/HuellaMap/pull/75) `3e62d0b` | 2026-12-12 02:45 | 105 / 5 | QA database, scoped TLS Elasticsearch, immutable artifact and integrated acceptance |
| HM-40 Analytics | #65 | [#76](https://github.com/MathiasFer/HuellaMap/pull/76) `a43834c` | 2026-12-12 04:13 | 106 / 5 | QA database, Kafka metadata access, artifact and gateway acceptance |
| HM-41 event contracts | #66 | [#77](https://github.com/MathiasFer/HuellaMap/pull/77) `6ff5c99` | 2026-12-12 04:44 | 26 / 6 | Consumer-first promotion and automated compatibility evidence |
| HM-42 replay and deduplication | #67 | [#78](https://github.com/MathiasFer/HuellaMap/pull/78) `7c7bafe` | 2026-12-12 05:13 | 21 / 4 | Reviewed Flyway rollout and independent QA runbook rehearsal |
| HM-43 n8n | #68 | [#79](https://github.com/MathiasFer/HuellaMap/pull/79) `e6f0f75` | 2026-12-12 06:58 | 40 / 5 | Private TLS, authenticated webhook and delivery activation |
| HM-44 gateway | #69 | [#80](https://github.com/MathiasFer/HuellaMap/pull/80) `eabced2` | 2026-12-12 07:17 | 21 / 5 | QA secrets, TLS Elasticsearch, Keycloak audiences, readiness and route acceptance |
| HM-45 domain and TLS | #70 | [#81](https://github.com/MathiasFer/HuellaMap/pull/81) `db71194` | 2026-12-12 07:46 | 3 / 1 | University origin TLS, redirect, alert delivery and private expiry evidence |
| HM-46 Identity Terraform reconciliation | #71 | [#82](https://github.com/MathiasFer/HuellaMap/pull/82) `e949d0f` | 2026-12-12 08:04 | 5 / 2 | Issue closed. Repository reconciliation includes a pinned pilot OIDC probe and a mocked test. Carry the approved baseline into HM-37. |
| HM-47 controlled outbox activation | #72 | Pending | — | — | Consumer readiness and approved activation |
| HM-37 selective delivery | #51 | Pending | — | — | Four gates bound to immutable candidates |
| HM-38 final QA acceptance | #52 | Pending | — | — | Actual candidate evidence and published rollback record |

The 34 implementation commits use a Conventional Commits prefix and the issue key in the scope or message. This is a history inspection. The repository has a [PR template](../.github/pull_request_template.md), but CI commit lint and zero-finding secret scans were not evidenced. The inspected PRs showed successful applicable workflow jobs and zero recorded independent APPROVED reviews. The QA/PROD refs inspected were `df6182f` and `ea61289`. Their ancestry does not establish deployment of the Sprint 2 blocks. Dev is protected and the audited first-parent range contains nine PR merges and no direct commits. HM-36 landed as one broad 130-file PR instead of its proposed three review blocks. The later PRs separate the functional scopes and generally carry their own operational documentation.

## Inventory and worktrees

Every one of the 130 unique paths in the [original inventory](hm-37-delivery-inventory.md) is in the net PR #63 diff, and every path still exists in dev. No required HM-36 inventory path is unpublished. This comparison identifies path coverage. Later issues intentionally update some contents.

Tracked or untracked pending changes were observed only in the HM-39 worktree. Git showed four modified files (`compose.yaml`, `scripts/local-task.mjs`, `scripts/provision-rds-databases.py` and the platform `postgres-rds.tf`) and nine untracked files (seven draft event schema/fixtures, `search-qa-ecs.tf`, and the Search Nx project). Six fixture names overlap the versioned HM-41 files. HM-44 provides the canonical projection ECS design. The draft Search infrastructure and contract require review against these owners before any reuse. The local Compose, Nx and database tooling are candidates to triage with HM-37. The audit found no unmerged index paths and no worktree HEAD commits outside dev. The old HM-39, HM-40, HM-41, HM-42, HM-43, HM-44, HM-45 and HM-46 heads lag dev. HM-46 remains locked; lag alone does not establish that an active worktree can be retired.

### HM-37 review inputs from HM-39

These 13 paths are recorded for triage. The audit publishes only this list. The original files remain in the HM-39 worktree.

| Review area | Git status | Path |
|---|---|---|
| Local orchestration | Modified | `compose.yaml` |
| Local orchestration | Modified | `scripts/local-task.mjs` |
| Local orchestration | Untracked | `services/search-service/project.json` |
| RDS provisioning | Modified | `scripts/provision-rds-databases.py` |
| RDS provisioning | Modified | `infrastructure/terraform/stacks/platform/postgres-rds.tf` |
| ECS deployment | Untracked | `infrastructure/terraform/stacks/platform/search-qa-ecs.tf` |
| Draft contract | Untracked | `contracts/events/reports/report-event.v2.schema.json` |
| Draft contract | Untracked | `contracts/events/reports/v1/report-created.json` |
| Draft contract | Untracked | `contracts/events/reports/v1/report-updated.json` |
| Draft contract | Untracked | `contracts/events/reports/v1/report-closed.json` |
| Draft contract | Untracked | `contracts/events/reports/v2/report-created.json` |
| Draft contract | Untracked | `contracts/events/reports/v2/report-updated.json` |
| Draft contract | Untracked | `contracts/events/reports/v2/report-closed.json` |

For closure, record the independent reviewer and review result for each block, attach a scoped zero-finding secret scan, and map each merged PR to the manifest ID and immutable artifacts of the validated candidate. Leave unresolved links explicitly pending. Keep the existing commit traceability alongside that evidence.

## Four required gates for HM-37

| Gate | Existing executable evidence | Gap before production promotion |
|---|---|---|
| Unit | Reports Maven, Keycloak configuration and web unit checks in PR/QA. Search and Analytics have Maven suites. | Run explicit affected suites for all four services and frontend with machine-readable results. |
| Functional | Reports API, Keycloak local integration, shell and Compose checks. Search/Analytics Testcontainers, contract/schema and n8n behavioral tests exist. | Run the projection and replay suites, contract compatibility, authenticated n8n behavior and the relevant mocked Terraform tests. Image building and syntax checks cover buildability only. |
| Load | QA runs Reports k6. Photo and Analytics k6 scripts are checked in. | Wire applicable projections and photos to defined thresholds and capture stage, p95, failure ratio and throughput. Define Search traffic and thresholds before production eligibility. |
| End-to-end | QA runs authenticated Reports API E2E. Browser flows, Kafka projection E2E and private n8n integration have local tests. | Record real browser and gateway coverage, role enforcement, Search/Analytics projection and opt-in n8n delivery against the authorized QA candidate. |

The PR and QA workflows repeat Reports Maven verify, Keycloak realm/integration checks, shared shell and Compose validation, and frontend checks. The QA service inventory enumerates Dockerfiles rather than computing affected changes. This can rerun unaffected builds while the named Java test job still omits Search and Analytics. The PR gate summary is informational. QA stamps four gate results from the current required jobs and production checks the originating run and immutable release metadata. Preserve that fail-closed foundation and extend the scope of evidence. Bind each gate and its artifacts to exact source SHA, complete digest set, frontend checksum, deployment configuration and originating run. Reuse successful evidence only when the relevant inputs and policy match. Rerun affected tests or tests sensitive to environment and configuration changes. Reject missing, skipped, mismatched and failed evidence before promotion. The review makes no workflow changes.

## Frontend scope and closure

HM-25 and HM-31 cover the existing shared frontend and localization. HM-39/HM-40 cover backend APIs. HM-44 prepares routing, CORS and scopes while preserving the frontend. HM-38 defines Identity/Reports browser acceptance, and HM-49 packages the existing web app. No explicit Search/Analytics frontend implementation issue was found in the inspected GitHub backlog. The current frontend source has no direct calls to those APIs. Confirm ownership and scope with the maintainer.

HM-48 remains open for the last block, independent review evidence, secret scans, release-manifest traceability and candidate-bound quality gates. HM-37 is the next implementation step. HM-38 and controlled HM-47 rollout follow their approved prerequisites.
