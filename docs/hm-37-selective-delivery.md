# HM-37 selective delivery checkpoint

Source issue is [HM-37 / #51](https://github.com/MathiasFer/HuellaMap/issues/51). Baseline is dev at 28d6727. This change is repository-side only. Review inputs include the [HM-48 delivery audit](https://github.com/MathiasFer/HuellaMap/pull/83). The worktrees for HM-49, HM-50 and HM-51, web source, and package targets are outside scope.

## Current and proposed workflows

| Surface | Earlier behavior | HM-37 checkpoint |
|---|---|---|
| Pull request | Discovered present services. Java coverage ran Reports only. Summary was informational. | Affected rules select static checks, including Dockerfile validation. Independent contracts and redacted secret checks. Aggregate rejects missing required jobs and identifies intentional skips. |
| QA | Rebuilt all detected images and frontend. Gate labels were written together. ECS activation could skip the legacy container without proving the running image. | Diff requested artifacts against the validated active release, retain unchanged digests, and bind four actual job results to a candidate. Verify all configured ECS replicas before and after testing. |
| Production | Used a successful QA run and QA manifest metadata. | Require the originating immutable Actions artifact to match the full QA manifest, all four categories, the expected revision and a 30-day freshness window. Reuse digests already present in PROD. |
| Terraform | Separate repository validation and a manual plan/apply path. | Keep offline validation and a mocked Identity test. Manual workflow only checks a full plan against the explicit QA or PROD ref. Print addresses/actions only. Reject unresolved drift or mutations. |
| Rollback | Redeployed a previous release manifest. | Preserve exact selection and validated immutable artifacts. For ECS, use the approved historical task definitions and verify every replica through the documented Terraform and runtime procedures. |

The sole selector uses explicit dependency rules. Nx is insufficient as an authority because the Search project file is unmerged and gateway, shared contracts and deployment scripts extend beyond its graph. Unit and functional applicability includes downstream consumers, independently from artifact selection. Shared contract changes test Reports, Search, Analytics and n8n. Terraform-only changes use the separate offline Terraform workflow. Documentation-only changes leave service suites not applicable. Affected frontend changes get static validation on pull requests and application tests on QA. Native builds remain a separate workflow.

## Mandatory evidence

| Category | Required checks for the currently supported RC |
|---|---|
| Unit | Keycloak configuration, Reports unit subset, Search and Analytics Maven unit suites, n8n unit, frontend and desktop routing unit tests |
| Functional | Reports API, isolated PostgreSQL/Kafka/Elasticsearch, Reports-to-consumers canonical E2E as complementary integration evidence, isolated signed n8n workflow and recovery, local Keycloak PKCE |
| Load | Current QA Reports k6 thresholds and exported measurements |
| End-to-end | Authenticated Reports/Identity API flow and a read-only browser handoff to the QA OIDC login |

An isolated integration is complementary. Search, Analytics, private automation and new frontend flows require their own candidate-bound QA load and E2E evidence before they can be promoted. The pipeline refuses live QA promotion when affected runtime artifacts require these capabilities. Existing Analytics and photo k6 profiles need approved QA fixtures and credentials. Do not reuse results across different candidate inputs or mark unsupported flows as passed.

The manifest retains its compatible outer schema and gains a configuration SHA-256 of versioned deployment and test inputs, a QA runtime SHA-256, and versioned quality evidence. The runtime hash binds approved ECS targets, task definition revisions and expected digests. The manifest fingerprint also binds source SHA, environment, release ID, all image digests and the frontend checksum. QA records the required job results, workflow run ID and attempt. PROD verifies the completed jobs using the GitHub Actions API and recomputes the configuration fingerprint against the QA source and production merge commit. A change to those inputs requires fresh QA evidence. PROD downloads the immutable manifest artifact from that exact successful QA run and rejects any mismatch with the stored SSM manifest. The existing promotion PR approval gate remains required. The production artifact lifetime is bounded by a 30-day evidence window.

## QA operational prerequisites

1. Prepare the documented QA environment and confirm its account, regional credentials and trusted branch rules. Configure QA's non-secret `QA_ECS_BINDINGS` JSON object keyed by manifest service name with `cluster`, `service` and `container`. It targets approved live ECS services and does not accept an unverified subnet or host. Ensure DescribeServices, ListTasks and DescribeTasks access. The GitHub environment inventory exposed QA branch policy only during review. Confirm a protected PROD environment and independent reviewers before any promotion. Both checked-in state backends already enable S3 state locking. Keep credentials isolated and never export state or secrets in artifacts.
2. Use the existing active validated QA manifest as the immutable artifact baseline. For a planned rollout, `Deploy QA` with `stage_only=true` packages candidate images and the frontend while preventing deployment, activation and production evidence. Provision ECR and configure `PROJECTION_RDS_CA_SHA256` before staging projection images. Reuse the staged immutable digest and update the existing canonical Terraform service inputs in a separately approved full-stack plan. A subsequent QA run compares the actual task definitions and digests before testing, and again before sealing. CI does not create untracked ECS revisions or override the EC2 compute fence.
3. HM-46 already reconciled the parked Identity probe. The still-recorded synthetic Reports pilot drift is not a live-Reports dependency. The QA definition pins the observed revision 5 command SHA-256 and explicit port 8080. Terraform rejects this setting outside a parked QA synthetic task. A locked full QA plan is still needed to confirm zero drift. The full stack must pass without targets or unexplained replacements.
4. Provision independent Search and Analytics RDS databases and database roles using verified TLS, isolated SSM references and existing approved execution identities. Provision the Analytics ECR repository and pin the approved Search and Analytics image digests. Configure Elasticsearch private HTTPS and certificate trust. Verify Kafka connectivity and scope each consumer's topic and group permissions before enabling event delivery. Review Reports Flyway migrations against the live schema and existing outbox records before approval.
5. Reconcile the persistent QA Keycloak realm's analytics-service-audience client scope and assign it as an optional scope to the intended web and native public clients for PKCE step-up. Confirm the expected audience and roles in issued access tokens. Search and Analytics are currently unrouted in QA, and the realm returned invalid_scope for analytics-service-audience. Verify healthy ECS targets, then activate the approved API Gateway routes and validate both services with disposable QA accounts and synthetic fixtures. Provide the four QA_E2E_USER_A_USERNAME, QA_E2E_USER_A_PASSWORD, QA_E2E_USER_B_USERNAME and QA_E2E_USER_B_PASSWORD environment secrets through approved channels.
6. Prepare private n8n PostgreSQL, service-scoped JWT credentials, task runners and verified HTTPS readiness before enabling delivery. Keep the outbox paused. Configure the approved certificate monitoring schedule and notification destination, and verify alert delivery.
7. Demonstrate two consecutive releases in QA with a scoped Reports change, unchanged component digests and all four gates bound to the actual candidate. Verify the release manifest cannot be overwritten. Exercise rollback with prior approved digests and verified routing in 15 minutes or less. Reconcile the prior ECS revision through an approved full plan and verify runtime evidence. Once a migration writes new data, use the database recovery procedure. Retain manifests, artifacts and sanitized measurements. Revalidate the candidate after operational configuration changes outside the versioned fingerprint, including secret rotation and realm changes.

## HM-39 local inputs

| Path | Classification |
|---|---|
| `compose.yaml` | Separate decision. Coordinate local Compose and Nx interfaces with the other services. |
| `scripts/local-task.mjs` | Separate decision. Coordinate local Compose and Nx interfaces with the other services. |
| `services/search-service/project.json` | Separate decision. Coordinate local Compose and Nx interfaces with the other services. |
| `scripts/provision-rds-databases.py` | Still required as an operational capability. Approve separate roles and least-privilege grants before adopting the draft. |
| `infrastructure/terraform/stacks/platform/postgres-rds.tf` | Already integrated. HM-44 supplies service-specific RDS ingress. |
| `infrastructure/terraform/stacks/platform/search-qa-ecs.tf` | Obsolete. HM-44 supplies the reusable projection ECS design. |
| `contracts/events/reports/report-event.v2.schema.json` | Obsolete. HM-41 supplies the canonical schema and fixtures. |
| `contracts/events/reports/v1/report-created.json` | Obsolete. HM-41 supplies the canonical schema and fixtures. |
| `contracts/events/reports/v1/report-updated.json` | Obsolete. HM-41 supplies the canonical schema and fixtures. |
| `contracts/events/reports/v1/report-closed.json` | Obsolete. HM-41 supplies the canonical schema and fixtures. |
| `contracts/events/reports/v2/report-created.json` | Obsolete. HM-41 supplies the canonical schema and fixtures. |
| `contracts/events/reports/v2/report-updated.json` | Obsolete. HM-41 supplies the canonical schema and fixtures. |
| `contracts/events/reports/v2/report-closed.json` | Obsolete. HM-41 supplies the canonical schema and fixtures. |

## Frontend and packaging handoff

Feature pull requests run static TypeScript validation for affected web changes. The QA Unit Tests job runs web unit tests and the five Electron routing tests. The Search and Analytics Chromium scenarios remain runnable against mocked APIs using the HM-50/HM-51 commands. They are regression tools, and provide no live acceptance evidence. The mobile navigation adjustment allows the links to wrap at 360 px, resolving the Linux Chromium overflow.

The separate native workflow selects affected wrappers. Android uses Capacitor and Gradle with Java 21. Windows builds the Electron NSIS x64 installer. Each platform uses its own public QA configuration. Native artifacts retain the tested checkout SHA, workflow run, attempt and binary SHA-256. The QA debug APK and QA unsigned EXE remain outside the AWS release manifest. Signed distribution and real-device acceptance remain separate.

## Workflow boundaries and candidate coverage

| Branch / event | Execution |
|---|---|
| Pull requests targeting dev, qa or prod | Branch policy, affected paths, static validation, secret scan, workflow/tooling regression and mocked Terraform checks. Affected native packages build as separate QA artifacts. No application acceptance evidence. |
| QA push or authorized QA dispatch | Unit Tests and Functional Tests cover the complete candidate. Build only changed artifacts. Stage-only stops after packaging. Deploy requires the exact ECS digests already applied through approved canonical infrastructure. Then verify serving ECS targets, run Load Tests and End-to-End (E2E) Tests on the deployed candidate, and seal evidence before activating the manifest. |
| Approved QA to PROD promotion | Resolve the exact QA manifest and attempt. Unit Tests Gate, Functional Tests Gate, Load Tests Gate and E2E Tests Gate verify distinct GitHub job results without running the suites again. Every gate must pass before production promotion can start. |

Unchanged services retain their previous digests. Partial failed-job reruns cannot supply evidence from the same attempt. Use GitHub's Re-run all jobs after confirming the current baseline and resolving any interrupted deployment. QA intermediate artifact names and final release IDs include the attempt. Do not reuse artifacts or evidence across attempts. The report records which scopes were validated live and which were validated only in isolated integration.

The current live profile includes Identity and Reports, plus the previously approved web archive. New web bundles include Search and Analytics and can be staged only until their real routes, roles and browser tests are available. Search, Analytics and n8n artifacts likewise remain stage-only pending candidate-bound live API and UI, Kafka event propagation, automation, recovery and deduplication acceptance. Mocked browsers and isolated service fixtures are not live QA evidence.

Both live service compute markers are ECS. The public ALB serves Identity and Reports from their dedicated IP target groups, and the Reports HTTP API routes through VPC Link and the internal ALB to a second Reports target group. The EC2 ASG still supplies the web and default origin. The synthetic pilot is parked. Readiness requires prepositioned approved ECS digests before the workflow can touch the web host. Post-deployment and finalization checks validate running image digests, markers, target membership and routing. A different compute marker or topology requires explicit support before candidate activation.

## Recovery after a failed or interrupted QA deployment

1. Retrieve the baseline release ID recorded by the Build job before SSM deployment. Preserve that immutable manifest and the candidate ID. Use the deployment run, SSM command status and both release pointers to determine whether deployment or publication was interrupted.
2. Automatic recovery handles failed or cancelled deployment and unsuccessful verification, load, E2E or finalization when GitHub can schedule the recovery job. It uses the original validated baseline, never infers the target from a pointer that might already have changed, and verifies the baseline ECS image digests and routes before correcting the active pointer. The workflow cannot reconcile ECS digests through legacy EC2 scripts.
3. If GitHub cancels the entire run, do not assume the dependent recovery job ran. Check for in-flight SSM work and prevent overlapping changes. If ECS differs from the baseline, reconcile the exact saved digests and routes through the separately approved canonical infrastructure procedure. After confirming the rollback is safe for the database, manually dispatch Rollback from qa with environment qa and qa_baseline_release_id set to the recorded baseline. Verify both ALBs, HTTP API, ECS digests, the web marker and SSM pointers. Use the reviewed database recovery procedure if irreversible writes or migrations occurred.
4. Measure recovery from failure detection until verified baseline service. Acceptance still requires a demonstrated recovery in 15 minutes or less.

## Default branch change checklist

- GitHub still defaults to dev. The current prod tip ea61289 has no Actions workflows. Keep the feature to dev, dev to qa and qa to prod PR sequence explicit in branch creation, GitHub CLI commands, templates and contributor instructions. The default branch change would otherwise suggest prod as the target for feature work.
- Before switching, promote the reviewed workflows and their repository-local reusable workflows and scripts into prod. Verify all manual workflows are present on the future default branch and dispatch QA or PROD jobs only from their designated refs. No scheduled workflows are currently defined in the reviewed workflow directory. Review status check context names and rulesets for all three protected branches. Workflow references use local paths and pinned external actions.
- The prod environment API returned 404. Configure the restricted prod environment, reviewer protection and credential scope before enabling production promotion or changing the default. QA permits only the qa branch. Configure the separate qa-promotion-read environment restricted to prod and give it a QA identity with only the manifest SSM reads, ECR image reads and frontend release-object reads needed by the resolver. Put QA_PROMOTION_READ_AWS_ACCESS_KEY_ID, QA_PROMOTION_READ_AWS_SECRET_ACCESS_KEY and QA_PROMOTION_READ_AWS_SESSION_TOKEN in that dedicated environment only. Keep the existing qa branch restriction and production credentials separate. Test branch-policy and PR association behavior after the settings change. This review did not change repository settings.
