# Incremental PROD delivery

Status, 2026-12-14: sections 2 and 3 are implemented in this branch and tested offline. They have not run on GitHub. No GitHub setting, AWS resource or PROD pull request was changed.
Baselines: `prod` = `ea61289`; validated QA = `a3c8457` (release `qa-a3c8457152b5-49211302461-1`); `dev` = `66b4104`, same tree as `qa`.
It supersedes section 4.4 of `docs/hm-38-prod-delivery-handoff.md` (`1de43a4`). That document lists #146 as open; it is closed.

## 1. Policy observed before this change

| Control | State |
|---|---|
| Branch Policy | `dev` accepts only `feature/HM-<n>-slug` with title `HM-<n>: `. `qa` accepts only `dev`. `prod` accepts only `qa`. |
| Ruleset on `dev`, `qa`, `prod` | No deletion, no force push, PR required, resolved threads, only `Validate Branch Policy` required, **0 approvals**, no bypass actors. |
| Classic protection on `qa` | Eight required checks, including the four test categories, strict, applies to administrators. |
| `prod` | No protection beyond the ruleset. Tests and approval are **not** required to merge. |
| Environments | `qa` and `qa-terraform-apply` exist. `prod` and `qa-promotion-read` do not. GitHub creates a missing environment **without protection** when a job first references it. |
| Jira | No workflow, webhook or autolink in the repository. Keys in branches and titles are the only visible link. A GitHub App installation was not inspected. |
| Default branch | `dev`. |
| Reviewer | JuanGuevara90 has write access, so an approval from that account counts. |

## 2. Branch policy

Implemented in `scripts/branch-policy.sh`. The rules and the authorization step are in
[github-settings-production-gate.md](github-settings-production-gate.md#branch-policy).
`release/*` stays rejected until the owner sets `PROD_RELEASE_BRANCH`.

## 3. Promotion flow

1. Changes reach `qa` through `dev`, with the four categories. The increment check compares with the tip of `qa`; it does not require that commit to have been deployed or sealed.
2. The owner sets `PROD_RELEASE_BRANCH` to the exact branch. `release/prod-<NN>-slug` starts at the current `prod` and takes whole files from `qa`: `git checkout origin/qa -- <paths>`. Nothing is edited there.
3. `Validate Branch Policy` requires every changed path to be byte-identical to `qa`. A correction goes through `dev` and `qa` first.
4. Unit, Functional, Load and End-to-End Tests run on the PR merge tree (`prod` + increment), and the four gates verify that same run. Evidence from QA is never reused for it.
5. Owner and reviewer approve. The merge **does not deploy**: `deploy-prod.yml` only starts by hand, rejects `release/*` merges, and is absent from `prod` until increment 53.
6. After increment 53 the `prod` tree must equal the sealed QA tree. A final zero-line `qa` → `prod` merge then links the 247 original commits.

Why final-state slices and not the historical merges: old trees have no `qa-candidate.yml`, so they cannot produce the four categories, and the reviewer would read superseded code (96,958 added and 4,585 removed lines across the `dev` merges).

## 4. Size of `ea61289..df1f7d2`

Measured at the commit that implements sections 2 and 3, without later documentation. It contains the validated QA
content plus the delivery changes that still have to reach `qa`.

799 files, +93,454 / −1. The 247 commits up to `a3c8457` (108 merges, 139 changes) are all traced to a PR; the later ones have no PR yet.
Reviewable 80,522: code 51,336, tests 20,561, docs 8,625. Not reviewable line by line: lockfiles 9,505; generated 3,427 (Maven/Gradle wrappers and vector resources, the n8n workflow built by `build-workflow.mjs`, the seed built by `make_search_seed.py`). 27 binary files.

About 1,000 reviewable lines per PR would need about 80 PRs. 53 coherent increments average 1,519. The four above 2,500 are: 01 (gates and the first service must land together), 19 (1,204 lines are the OpenAPI JSON), 37 (one Terraform root module) and 52 (historical docs).

## 5. Sequence

| # | Increment | Depends on | Files | Code | Tests | Docs | Reviewable | Lockfiles | Generated | Source PRs |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| 01 | CI gates and Identity (first runnable cut) | — | 44 | 2,359 | 1,177 | 427 | 3,963 | 0 | 0 | #2, #6, #10, #18, #20, #23, #25, #26, #36, #38, #53, #57, #58, #59, #63, #75, #80, #86, #91, #96, #100, #101, #102, #103, #104, #106, #109, #113, #114, #136 |
| 02 | Monorepo and local environment | 01 | 5 | 129 | 0 | 0 | 129 | 1,729 | 0 | #53, #56, #60, #61, #79 |
| 03 | Event contracts | 01 | 13 | 828 | 0 | 57 | 885 | 0 | 0 | #77, #79 |
| 04 | Reports: domain, ports, DTOs, schema, configuration | 03 | 37 | 808 | 0 | 0 | 808 | 0 | 488 | #23, #25, #26, #53, #56, #57, #60, #61, #63, #77, #78, #79 |
| 05 | Reports: persistence and object storage | 04 | 10 | 1,117 | 215 | 0 | 1,332 | 0 | 0 | #23, #25, #56, #57, #60, #61, #63, #77, #78, #79 |
| 06 | Reports: images, Groq and geocoding | 04 | 14 | 1,086 | 639 | 0 | 1,725 | 0 | 0 | #23, #57, #60 |
| 07 | Reports: outbox, consumer and n8n client | 05 | 12 | 668 | 614 | 0 | 1,282 | 0 | 0 | #23, #26, #61, #77, #79 |
| 08 | Reports: API, security, startup | 05, 06, 07 | 12 | 1,127 | 178 | 0 | 1,305 | 0 | 0 | #23, #25, #56, #57, #59, #60, #63, #78 |
| 09 | Reports: integration tests, load, E2E and local operation | 08 | 8 | 452 | 1,709 | 272 | 2,433 | 0 | 0 | #23, #25, #26, #36, #38, #53, #56, #57, #60, #61, #63, #77, #78, #79, #97 |
| 10 | Search: build and domain | 03 | 25 | 680 | 299 | 0 | 979 | 0 | 488 | #75 |
| 11 | Search: application and ports | 10 | 24 | 881 | 849 | 0 | 1,730 | 0 | 0 | #75 |
| 12 | Search: Elasticsearch and PostgreSQL | 11 | 17 | 1,213 | 56 | 0 | 1,269 | 0 | 0 | #75 |
| 13 | Search: Kafka consumer and quarantine | 12 | 19 | 904 | 521 | 0 | 1,425 | 0 | 0 | #75, #77 |
| 14 | Search: API, rebuild, security, startup | 13 | 13 | 1,161 | 226 | 0 | 1,387 | 0 | 0 | #75, #80 |
| 15 | Search: integration tests and local operation | 14 | 5 | 197 | 818 | 0 | 1,015 | 0 | 0 | #6, #8, #15, #16, #36, #63, #75, #78, #80, #86, #92, #93, #94, #97, #116, #122, #126, #128, #130, #134, #138, #142 |
| 16 | Analytics: build, domain, indicators | 03 | 32 | 1,054 | 278 | 0 | 1,332 | 0 | 488 | #76, #78 |
| 17 | Analytics: application and ports | 16 | 21 | 860 | 750 | 0 | 1,610 | 0 | 0 | #76, #78, #107, #108 |
| 18 | Analytics: persistence and Kafka consumer | 17 | 23 | 1,701 | 0 | 0 | 1,701 | 0 | 0 | #76, #77, #78, #107, #108 |
| 19 | Analytics: API, security, startup | 18 | 22 | 2,244 | 538 | 0 | 2,782 | 0 | 0 | #76, #77, #78, #80 |
| 20 | Analytics: integration tests and load profile | 09, 15, 19 | 9 | 263 | 1,340 | 0 | 1,603 | 0 | 0 | #76, #78, #80, #103, #105, #108 |
| 21 | n8n: workflow, schema, validation | 03, 07 | 16 | 1,153 | 478 | 125 | 1,756 | 0 | 1,068 | #61, #63, #79, #97, #98, #102 |
| 22 | Web: base, session, API client, platform | 08 | 28 | 1,232 | 584 | 165 | 1,981 | 2,825 | 0 | #25, #26, #36, #53, #54, #56, #57, #58, #59, #60, #87, #88, #89 |
| 23 | Web: geolocation and map | 22 | 11 | 875 | 506 | 0 | 1,381 | 0 | 0 | #25, #56, #57, #58, #89 |
| 24 | Web: report components and photos | 23 | 9 | 1,222 | 302 | 0 | 1,524 | 0 | 0 | #54, #56, #57, #58, #60, #87 |
| 25 | Web: search | 24 | 6 | 846 | 465 | 0 | 1,311 | 0 | 0 | #54, #87, #89 |
| 26 | Web: Analytics dashboard | 22 | 10 | 948 | 138 | 0 | 1,086 | 0 | 0 | #88, #89 |
| 27 | Web: styles | 22 | 2 | 2,083 | 0 | 0 | 2,083 | 0 | 0 | #25, #54, #56, #57, #58, #86, #87, #88 |
| 28 | Web: pages, routes, assembly, integration E2E | 20, 25, 26, 27 | 13 | 649 | 859 | 0 | 1,508 | 0 | 0 | #25, #26, #54, #56, #57, #58, #59, #60, #87, #88, #89, #91 |
| 29 | QA browser E2E and photo load | 28 | 3 | 0 | 204 | 0 | 204 | 0 | 0 | #56, #59, #86 |
| 30 | Browser E2E and test data | 29 | 7 | 0 | 971 | 0 | 971 | 0 | 525 | #56, #58, #59, #60, #86, #87, #88 |
| 31 | Terraform: bootstrap, network, security, ALB | 01 | 19 | 1,280 | 0 | 50 | 1,330 | 26 | 0 | #4, #6, #8, #10, #16, #18 |
| 32 | Terraform: EC2 compute, ECR, frontend S3 | 31 | 11 | 907 | 0 | 0 | 907 | 0 | 0 | #12, #15, #18, #23, #26, #34, #36, #62, #63 |
| 33 | Terraform: data plane and RDS | 31 | 13 | 1,128 | 58 | 0 | 1,186 | 26 | 0 | #16, #18, #63, #80 |
| 34 | Terraform: Reports on ECS | 31 | 14 | 698 | 253 | 0 | 951 | 25 | 0 | #63, #80, #86, #92, #128, #136 |
| 35 | Terraform: API Gateway and ECS projections | 31 | 10 | 644 | 221 | 0 | 865 | 25 | 0 | #63, #80, #92, #93, #97 |
| 36 | Storage broker | 05 | 15 | 1,024 | 0 | 0 | 1,024 | 0 | 0 | #63 |
| 37 | Terraform: root stack (atomic) | 32, 33, 34, 35, 36 | 22 | 2,864 | 74 | 0 | 2,938 | 29 | 0 | #6, #8, #12, #15, #16, #18, #63, #80, #82, #86, #92, #97, #117 |
| 38 | Terraform: environments, docs, deploy script | 37 | 18 | 550 | 0 | 935 | 1,485 | 0 | 0 | #6, #8, #10, #12, #15, #16, #36, #62, #63, #80, #86 |
| 39 | Release library and tests | 01 | 11 | 1,123 | 1,016 | 0 | 2,139 | 0 | 0 | #18, #26, #28, #36, #63, #86 |
| 40 | EC2 service deployment | 39 | 5 | 1,111 | 119 | 0 | 1,230 | 0 | 0 | #18, #20, #23, #28, #30, #32, #34, #36, #62, #63, #86 |
| 41 | Data plane operations | 33 | 8 | 1,266 | 0 | 0 | 1,266 | 0 | 0 | #16, #18 |
| 42 | RDS rehearsal, restore, activation | 33 | 11 | 1,562 | 439 | 0 | 2,001 | 0 | 0 | #63 |
| 43 | n8n deployment, RDS, Kafka mTLS | 21, 41 | 8 | 1,327 | 102 | 0 | 1,429 | 0 | 0 | #63, #92, #97, #98 |
| 44 | Identity, Reports and projection provisioning | 37 | 9 | 1,780 | 108 | 0 | 1,888 | 0 | 0 | #20, #23, #26, #36, #63, #92, #93, #96 |
| 45 | Release evidence and verifiers | 39 | 12 | 983 | 832 | 0 | 1,815 | 0 | 0 | #6, #81, #86, #92, #95, #97, #101, #107, #109, #113, #114, #120, #124, #128, #132, #136, #140 |
| 46 | QA and rollback workflows | 40, 42, 43, 45 | 4 | 1,239 | 927 | 0 | 2,166 | 0 | 0 | #18, #20, #26, #30, #32, #34, #36, #63, #86, #92, #94, #96, #98, #101, #107, #111, #113, #114, #136 |
| 47 | Desktop and Android | 28 | 73 | 1,262 | 585 | 0 | 1,847 | 4,810 | 370 | #86, #89, #91 |
| 48 | HM-36 Terraform pilots (QA only) | 37 | 12 | 1,317 | 219 | 0 | 1,536 | 10 | 0 | #63 |
| 49 | HM-36 broker proof of concept (QA only) | 36 | 7 | 0 | 894 | 0 | 894 | 0 | 0 | #63 |
| 50 | Docs: ADRs | — | 10 | 0 | 0 | 1,592 | 1,592 | 0 | 0 | #6, #8, #10, #12, #15, #16, #18, #26, #34, #36, #63, #79, #101 |
| 51 | Docs: services and operations | — | 13 | 20 | 0 | 2,145 | 2,165 | 0 | 0 | #18, #26, #36, #53, #56, #60, #61, #63, #75, #76, #78, #79, #101, #108 |
| 52 | Docs: HM-35..HM-49 evidence | — | 23 | 0 | 0 | 2,857 | 2,857 | 0 | 0 | #62, #63, #78, #79, #80, #81, #82, #83, #86, #89, #91, #92, #93, #94, #95, #96, #97, #101, #106, #107, #108, #113, #136 |
| 53 | PROD deployment enablement | 46 | 1 | 511 | 0 | 0 | 511 | 0 | 0 | #18, #26, #86, #101, #136 |
| | **Total** | | **799** | **51,336** | **20,561** | **8,625** | **80,522** | **9,505** | **3,427** | |

Lanes after 03: Reports (04–09), Search (10–15), Analytics (16–20). After 01: Terraform (31–38) and release scripts (39–46). Review lanes in parallel; merge one at a time, because each merge changes the tree the next one must test.

Checked locally by materializing each accumulated cut:
- Java (04–20): all 17 cuts compile, main and test code. Their tests were **not** run.
- Web (22–28): all 7 cuts type-check and pass their unit tests (44 tests at 22, 161 at 28).
- Every cut (01-53): the files that the workflows need are present, and every Compose file is valid.
- Increment 01: the four categories passed on a disposable copy of its exact tree. Load made 52,444 requests with no failures.
- Terraform, scripts, native apps and the four categories from 02 on: **not** run per increment.

## 6. Validation of each increment

| Category | Content on the accumulated tree |
|---|---|
| Unit | Every service present, from its first increment |
| Functional | Identity from 01, Reports from 09, Search from 15, Analytics from 20, n8n from 21 |
| Load | Identity from 01, Reports from 09, Analytics from 20 |
| End-to-End | Identity login from 01, Reports lifecycle from 09, Search read from 15, all web flows from 28 |

A service becomes runnable with its `Dockerfile`, so each `Dockerfile` travels in the last increment of its service,
with its load and E2E tests. CI lists absent and incomplete components as not covered, never as passed.
The delivery-script suites start at 46, when all the scripts and workflows they test are present. They passed on that exact tree.
Docs increments (50-52) run the same four categories on the accumulated tree.

Alignment with Codex (`7a754b9`): its scope-aware candidate jobs are reused. Its live seal still requires the full scope.
That needs no change, because increments are never sealed or deployed.

Cost: the last eight QA Candidate runs took 11 to 13 minutes each.

## 7. PROD as default branch and deployment authorization

Switch the default branch only when all of these hold:
1. `prod` requires one approval (not the author), dismissal of stale approvals, approval of the last push, up-to-date branches, the four test categories, `Secret scan`, `Repository validation status` and Branch Policy, with no bypass.
2. Environment `prod` exists with a required reviewer, self-review prevented and only branch `prod` allowed. `qa-promotion-read` exists with read-only credentials.
3. `deploy-prod.yml` has no `push` trigger. It is dispatched with an exact release ID and waits for the environment approval.
4. `prod` contains every manually dispatched workflow (46, 47 and 53). GitHub dispatches a workflow only if its file is on the default branch, so an earlier switch would disable Deploy QA, the Terraform release and rollback.
5. The team accepts the side effects: new PRs target `prod` by default, and `Closes #n` acts on merges to `prod`, not `dev`.

Reverting the switch is one setting. Conditions 1 and 2 are safe to apply now; both need owner authorization.

## 8. Functional diagnosis (read-only, 2026-12-14 13:55 UTC)

AWS credentials are expired, so there are no logs, target health or ECS state here. "Confirmed" means observed over public HTTPS or fixed by the deployed configuration at `a3c8457`.

| Item | Finding | Smallest correction |
|---|---|---|
| **Web (new)** | Confirmed: `/` returns 503 from the load balancer. Its default target is the EC2 group. Reports, geocoding and Identity (ECS) return 200. The web smoke test passed at 04:24 UTC. Probable: the EC2 instances are stopped or unhealthy, for example after the AWS Academy session ended. | Owner checks target health and instance state |
| Groq | Confirmed in configuration: the Reports ECS task sets neither `GROQ_ENABLED` nor `GROQ_API_KEY`, and the default is `false`. The API answers "Image analysis is not configured". Routing and HTTPS egress are fine. | Add both to the task, with the key at `/huellamap/qa/reports-service/ecs/GROQ_API_KEY`; extend `APPROVED_ENVIRONMENT` in the plan checker, which rejects the change today |
| Search | Confirmed: `expose = false`, so no API Gateway route. The listener rule exists only on the private load balancer, while the web calls its own origin. **`expose = true` alone does not fix the web.** | Choose a public route or `VITE_SEARCH_API_BASE_URL`, then expose |
| Analytics | Same two causes. It also needs the `analytics-service-audience` token. With no events and a minimum cohort of 5, it would show no data. | Same decision, then event data |
| API Gateway | Confirmed: projection routes are created only when exposed. The public load balancer forwards only `/auth`, `/api/reports` and `/api/geocoding`. The stage limit is 5 requests/s, burst 10. | Follows the Search decision; review the limit |
| Kafka | Confirmed: `*_CONSUMER_ENABLED = "false"` is a literal in the module and the plan checker requires it. The mTLS listener on 9094 was added by script and is not in the data host template, so replacing the host loses it. | Make it an input; add the listener to the template |
| Elasticsearch | It shares the data host. Search readiness includes it, so a stopped host makes Search unready. With consumers disabled, report events are not indexed. | Check the host; backfill after activation |
| Reports outbox | Confirmed: bootstrap is `127.0.0.1:1`, `N8N_ENABLED = "false"`, both enforced by a Terraform precondition. The task has no network rule to Kafka. One flag controls the outbox, the consumer and n8n, so Kafka publishing cannot start without n8n. | HM-47: separate flags, network rule, producer TLS identity |
| n8n | No events can arrive while the outbox is paused. Its own runtime state was not checked. | After HM-47 |

The sealed QA release lists Search, Analytics, Kafka propagation, n8n delivery and consumer recovery as `unverified_live`. The live HM-38 integration step runs only when `QA_LIVE_INTEGRATION_E2E` is `true`, and that variable is not set.

Suggested order: web, Groq, Search/Analytics routing, then HM-47 (#72, open) for outbox, consumers, backfill and n8n.

## 9. PROD blockers

1. The ECS modules accept only QA (`environment == "qa"`, account 485209667102). PROD inputs define no ECS, RDS, API Gateway, HTTPS certificate or frontend path for Search and Analytics. **The current QA architecture cannot be deployed to PROD.**
2. Releases promote only Identity and Reports. Search and Analytics have no PROD delivery path.
3. Rollback does not move ECS services.
4. Reports on ECS runs with Flyway disabled and has no pipeline migration step.
5. Two gitleaks findings. The scan of `df6182f..` in #99 passed, so they are in `ea61289..df6182f` (HM-14..HM-26). Not classified: the scan output is redacted and Docker was not running locally.
6. Sections 7.1 and 7.2 are not configured.

Blockers 1 to 4 block **deployment**, not review or merge of the increments.

## 10. Decisions

Approved by the owner on 2026-12-14:

1. The 53 increments are a flexible baseline. Split or join them when the reviewed content requires it.
2. The QA-only pilots (48 and 49) are excluded once it is safe. The safe order is:
   - 49 (`tests/poc/`) has no dependents outside the pilots.
   - 48 holds the only Terraform for the storage broker, which stays. Extract the broker module first.
   - Delete both from `dev` and `qa`. Only leaving them out of `prod` is not enough: the final `qa` -> `prod` merge,
     which deployment requires, would bring them back.

   Done in `dev`. `tests/storage-broker/` keeps the two tests of the broker that stays. The HM-36 documents still mention
   the deleted files as history; they are in Git before this change.

Changes to the sequence when the pending branches reach `qa`:

| Content | Increment |
|---|---|
| `infrastructure/terraform/stacks/clean-platform/` (`d3ae015`) | New 54, after 32-36 |
| `scripts/run-reports-ecs-task.py`, `tests/cicd/test-reports-migration.py` (recovery branch) | 46 |
| `ReportsMigration` and its test (recovery branch) | 08 and 09, by the current rules |

### Publishing the new policy

The policy on `dev` accepts only `feature/HM-<n>-slug`, and `pull_request` checks run the workflow of the merged tree.
A `maintenance/*` PR would therefore be approved by the very rule it adds. To avoid that, the first PR must satisfy the
**current** policy:

1. Reopen HM-37 (Selective CI/CD and Terraform Automation). No new Jira issue is needed.
2. PR 1 to `dev`: new branch `feature/HM-37-delivery-policy-bootstrap`, title `HM-37: ...`. It contains `7a754b9`, `e47ab11`,
   `df1f7d2` and `867e6d4`. The other reviewer approves it, although GitHub does not require that yet.
3. Use a **merge commit**, not squash or rebase. The two branches below start from `7a754b9`.
4. From then on the new policy applies. PR 2: `maintenance/clean-terraform-bootstrap`. PR 3: `maintenance/deployment-recovery`, when finished.
5. `dev` -> `qa` as usual, with its eight required checks. The merged tree has no `push` trigger in Deploy QA, so it does not deploy.
6. Increment 01 can start after the settings of section 7.1 and `PROD_RELEASE_BRANCH` are in place.

## Appendix: path rules

Applied in order, first match wins. Every one of the 799 files matches exactly one increment. Python `re.match` syntax.

| # | Paths |
|---|---|
| 01 | `\.github/(pull_request\|workflows/(\.gitkeep\|branch-policy\|ci\|qa-candidate\|prod-promotion-gates))` ; `scripts/(affected-components\|candidate-(evidence\|images)\|qa-java-tests\|release-(evidence\|increment))\.py` ; `scripts/(candidate-stack\|branch-policy)\.sh` ; `tests/load/identity-api\.js` ; `tests/cicd/test-(branch-policy\|release-increment)` ; `tests/ephemeral/` ; `services/identity-service/` ; `tests/identity/(?!test_hm38)` ; `README\.md$\|\.gitignore$\|\.gitattributes$\|\.gitleaksignore$` ; `[a-z]+/(.*/)?\.gitkeep$` |
| 02 | `README\.md$\|\.env\.example$\|nx\.json$\|package\.json$\|package-lock\.json$` ; `scripts/local-task` |
| 03 | `contracts/events/` |
| 04 | `services/reports-service/(?!src/\|compose\|README\|Dockerfile)` ; `services/reports-service/src/main/java/org/huellamap/reports/(domain\|application/port)/` ; `services/reports-service/src/main/java/org/huellamap/reports/(api/(CreateReportRequest\|UpdateReportRequest\|ReportResponse\|ReportImageResponse\|GeocodingSuggestion\|ImageAnalysisResponse)\|application/(SanitizedImage\|PublicPhotoAccess)\|infrastructure/StoredImage)` ; `services/reports-service/src/main/resources/` |
| 05 | `services/reports-service/src/main/java/org/huellamap/reports/infrastructure/(Report\|S3\|Broker\|Object\|Storage\|Outbox)` ; `services/reports-service/src/main/java/org/huellamap/reports/config/(Broker)?Storage` ; `services/reports-service/src/test/java/org/huellamap/reports/infrastructure/(Broker\|Seaweed\|Report)` |
| 06 | `services/reports-service/src/main/java/org/huellamap/reports/infrastructure/(Groq\|Photon)` ; `services/reports-service/src/main/java/org/huellamap/reports/application/(Analysis\|Image\|Geocoding)` ; `services/reports-service/src/main/java/org/huellamap/reports/config/(Groq\|ImageAnalysis)` ; `services/reports-service/src/test/java/org/huellamap/reports/(infrastructure/(Groq\|Photon)\|application/(Analysis\|Image\|Geocoding))` |
| 07 | `services/reports-service/src/main/java/org/huellamap/reports/(infrastructure/(N8n\|Failed)\|application/(N8n\|Failed\|Outbox\|ReportEvent\|.*Backfill)\|config/(Kafka\|N8n\|Event))` ; `services/reports-service/src/test/java/org/huellamap/reports/(infrastructure/N8n\|application/(N8n\|Failed\|Outbox\|ReportEvent))` |
| 08 | `services/reports-service/src/main/java/org/huellamap/reports/` ; `services/reports-service/src/test/java/org/huellamap/reports/(application\|config\|infrastructure)/` ; `contracts/openapi/(reports\|\.\|README)` |
| 09 | `services/reports-service/` ; `compose\.yaml$` ; `contracts/openapi/(?!search\|analytics)` ; `tests/(load/reports-api\|e2e/test_reports_api)` |
| 10 | `services/search-service/(?!src/\|compose\|README\|Dockerfile)` ; `services/search-service/src/main/java/org/huellamap/search/domain/` ; `services/search-service/src/test/java/org/huellamap/search/domain/` ; `services/search-service/src/test/java/org/huellamap/search/support/Reports` |
| 11 | `services/search-service/src/main/java/org/huellamap/search/application/` ; `services/search-service/src/test/java/org/huellamap/search/application/` ; `services/search-service/src/test/java/org/huellamap/search/support/InMemory` |
| 12 | `services/search-service/src/main/java/org/huellamap/search/adapter/out/` ; `services/search-service/src/main/resources/` ; `services/search-service/src/test/java/org/huellamap/search/adapter/out/` |
| 13 | `services/search-service/src/main/java/org/huellamap/search/adapter/in/(kafka\|scheduling)/` ; `services/search-service/src/test/java/org/huellamap/search/adapter/in/kafka/` ; `services/search-service/src/test/java/org/huellamap/search/support/EventFixtures` ; `services/search-service/src/test/resources/` |
| 14 | `services/search-service/src/main/java/org/huellamap/search/` ; `services/search-service/src/test/java/org/huellamap/search/(adapter\|config)/` ; `contracts/openapi/search` |
| 15 | `services/search-service/` ; `infrastructure/terraform/environments/qa/env\.tfvars$` |
| 16 | `services/analytics-service/(?!src/\|compose\|README\|Dockerfile\|scripts/)` ; `services/analytics-service/src/main/java/org/huellamap/analytics/domain/` ; `services/analytics-service/src/test/java/org/huellamap/analytics/domain/` |
| 17 | `services/analytics-service/src/main/java/org/huellamap/analytics/application/` ; `services/analytics-service/src/test/java/org/huellamap/analytics/application/` ; `services/analytics-service/src/test/java/org/huellamap/analytics/support/(?!Events\|ReportHistory\|.*IT\|.*Container\|.*Kafka\|.*Stack)` |
| 18 | `services/analytics-service/src/main/java/org/huellamap/analytics/adapter/(out\|in/kafka)/` ; `services/analytics-service/src/main/resources/` |
| 19 | `services/analytics-service/src/main/java/org/huellamap/analytics/` ; `services/analytics-service/src/test/java/org/huellamap/analytics/(adapter\|config)/` ; `services/analytics-service/src/test/java/org/huellamap/analytics/support/Events` ; `services/analytics-service/src/test/resources/` ; `contracts/openapi/analytics` |
| 20 | `services/analytics-service/` ; `tests/load/analytics` |
| 21 | `automation/` |
| 22 | `frontend/(?!src/\|index\.html)` ; `frontend/src/(api\|auth\|apiBase\|vite\|config\|types\|format\|searchApi\|setup\|test)[^/]*$` ; `frontend/src/(auth\|platform)/` ; `frontend/src/assets/` |
| 23 | `frontend/src/adapters/` ; `frontend/src/components/location/` ; `frontend/src/components/reports/reportFormState` |
| 24 | `frontend/src/components/reports/(?!reportPhotos\.test)` |
| 25 | `frontend/src/(search\|components/search)/` ; `frontend/src/pages/ReportsPage` |
| 26 | `frontend/src/(analytics\|components/analytics)/` ; `frontend/src/pages/AnalyticsPage\.tsx` |
| 27 | `frontend/src/.*\.css$` |
| 28 | `frontend/` ; `tests/e2e/test_qa_integration` |
| 29 | `tests/e2e/(test_qa\|test_identity)` ; `tests/load/` |
| 30 | `tests/e2e/` |
| 31 | `infrastructure/terraform/(bootstrap\|modules/(networking\|security\|load-balancer))/` |
| 32 | `infrastructure/terraform/modules/(compute\|ecr\|frontend-s3)/` |
| 33 | `infrastructure/terraform/modules/(data\|postgres-rds)/` |
| 34 | `infrastructure/terraform/modules/reports-ecs/` |
| 35 | `infrastructure/terraform/modules/(reports-http-api\|projection-ecs)/` |
| 36 | `infrastructure/storage-broker/` ; `scripts/(stage-reports-v3-broker\|provision-qa-reports-broker)` |
| 37 | `infrastructure/terraform/stacks/platform/(?!README)` |
| 38 | `infrastructure/terraform/stacks/platform/` ; `infrastructure/terraform/environments/` ; `infrastructure/terraform/[^/]+$` |
| 39 | `scripts/lib/` ; `tests/cicd/(test-release\|test-promotion\|test-account\|run-tests\|test-credentials)` ; `scripts/refresh-aws` |
| 40 | `scripts/(deploy-services\|verify-deployment)\.sh` ; `tests/cicd/(test-ssm\|test-nginx)` ; `\.github/workflows/reusable-deploy` |
| 41 | `scripts/.*data-(services\|compose\|secrets)` ; `scripts/verify-data` |
| 42 | `scripts/.*rds` ; `tests/cicd/test-rds` |
| 43 | `scripts/.*n8n` ; `scripts/qa-kafka` ; `tests/cicd/test-n8n` |
| 44 | `scripts/(provision-(?!ecs-pilot)\|configure-keycloak\|hm38-qa-keycloak\|reconcile-qa\|install-qa)` ; `tests/identity/` |
| 45 | `scripts/(release-evidence\|verify-qa\|check-\|select-qa\|qa-aws)` ; `tests/cicd/(test-hm37\|test-domain\|test-qa-build-reuse)` ; `\.github/workflows/(terraform\|validate-qa)` |
| 46 | `\.github/workflows/(deploy-qa\|qa-ecs\|rollback)` ; `tests/cicd/test-deploy-services` |
| 47 | `apps/` ; `tests/native/` ; `\.github/workflows/native` |
| 48 | `infrastructure/terraform/pilots/` ; `tests/cicd/test-hm36-pilot` ; `scripts/provision-ecs-pilot` |
| 49 | `tests/poc/` |
| 50 | `docs/adr/` |
| 51 | `docs/(hexagonal\|github-settings\|search-service\|analytics-service\|secrets\|manual\|n8n\|qa-\|reports-photo)` |
| 52 | `docs/` |
| 53 | `\.github/workflows/(deploy-prod\|prod-promotion)` |
