# HM-37 selective delivery checkpoint

Source issue is [HM-37 / #51](https://github.com/MathiasFer/HuellaMap/issues/51). Baseline is dev at e949d0f. This change is repository-side only. Review inputs include the [HM-48 delivery audit](https://github.com/MathiasFer/HuellaMap/pull/83). The worktrees for HM-49, HM-50 and HM-51, web source, and package targets are outside scope.

## Current and proposed workflows

| Surface | Earlier behavior | HM-37 checkpoint |
|---|---|---|
| Pull request | Discovered present services. Java coverage ran Reports only. Summary was informational. | Affected rules select service tests and Dockerfile checks. Independent contracts and redacted secret checks. Aggregate rejects missing required jobs and identifies intentional skips. |
| QA | Rebuilt all detected images and frontend. Gate labels were written together. ECS activation could skip the legacy container without proving the running image. | Diff requested artifacts against the validated active release, retain unchanged digests, and bind four actual job results to a candidate. Verify all configured ECS replicas before and after testing. |
| Production | Used a successful QA run and QA manifest metadata. | Require the originating immutable Actions artifact to match the full QA manifest, all four categories, the expected revision and a 30-day freshness window. Reuse digests already present in PROD. |
| Terraform | Separate repository validation and a manual plan/apply path. | Keep offline validation and a mocked Identity test. Manual workflow only checks a full plan against the explicit QA or PROD ref. Print addresses/actions only. Reject unresolved drift or mutations. |
| Rollback | Redeployed a previous release manifest. | Preserve exact selection and validated immutable artifacts. For ECS, use the approved historical task definitions and verify every replica through the documented Terraform and runtime procedures. |

The sole selector uses explicit dependency rules. Nx is insufficient as an authority because the Search project file is unmerged and gateway, shared contracts and deployment scripts extend beyond its graph. Unit and functional applicability includes downstream consumers, independently from artifact selection. Shared contract changes test Reports, Search, Analytics and n8n. Terraform-only changes use the separate offline Terraform workflow. Documentation-only changes leave service suites not applicable. Frontend-only changes build and test the web component. This work does not modify Nx or packaging.

## Mandatory evidence

| Category | Required checks for the currently supported RC |
|---|---|
| Unit | Keycloak configuration, Reports unit subset, Search and Analytics Maven unit suites, n8n unit, frontend type and unit tests |
| Functional | Reports API, isolated PostgreSQL/Kafka/Elasticsearch, Reports-to-consumers canonical E2E as complementary integration evidence, isolated signed n8n workflow and recovery, local Keycloak PKCE, tool and Compose validation |
| Load | Current QA Reports k6 thresholds and exported measurements |
| End-to-end | Authenticated Reports/Identity API flow and a read-only browser handoff to the QA OIDC login |

An isolated integration is complementary. Search, Analytics, private automation and new frontend flows require their own candidate-bound QA load and E2E evidence before they can be promoted. The pipeline refuses live QA promotion when affected runtime artifacts require these capabilities. Existing Analytics and photo k6 profiles need approved QA fixtures and credentials. Do not reuse results across different candidate inputs or mark unsupported flows as passed.

The manifest retains its compatible outer schema and gains a configuration SHA-256 of versioned deployment and test inputs, a QA runtime SHA-256, and versioned quality evidence. The runtime hash binds approved ECS targets, task definition revisions and expected digests. The manifest fingerprint also binds source SHA, environment, release ID, all image digests and the frontend checksum. QA records the explicit required job results and workflow run ID. PROD downloads the immutable manifest artifact from that exact successful QA run and rejects any mismatch with the stored SSM manifest. The existing promotion PR approval gate remains required. The production artifact lifetime is bounded by a 30-day evidence window.

## QA operational prerequisites

1. Prepare the documented QA environment and confirm its account, regional credentials and trusted branch rules. Configure QA's non-secret `QA_ECS_BINDINGS` JSON object keyed by manifest service name with `cluster`, `service` and `container`. It targets approved live ECS services and does not accept an unverified subnet or host. Ensure DescribeServices, ListTasks and DescribeTasks access. The GitHub environment inventory exposed QA branch policy only during review. Confirm a protected PROD environment and independent reviewers before any promotion. Both checked-in state backends already enable S3 state locking. Keep credentials isolated and never export state or secrets in artifacts.
2. Use the existing active validated QA manifest as the immutable artifact baseline. For a planned rollout, `Deploy QA` with `stage_only=true` packages candidate images and the frontend while preventing deployment, activation and production evidence. Provision ECR and configure `PROJECTION_RDS_CA_SHA256` before staging projection images. Reuse the staged immutable digest and update the existing canonical Terraform service inputs in a separately approved full-stack plan. A subsequent QA run compares the actual task definitions and digests before testing, and again before sealing. CI does not create untracked ECS revisions or override the EC2 compute fence.
3. HM-46 already reconciled the parked Identity probe. The still-recorded synthetic Reports pilot drift is not a live-Reports dependency. Verify revision 5 normalization and retire or reconcile it with independent approval. No state or actual plan was inspected in HM-37. The full stack must pass without targets or unexplained replacements.
4. Prepare independent RDS databases and roles, explicit SSM references, verified private Elasticsearch HTTPS, service-specific Keycloak audiences, readiness, and approved gateway routes for Search and Analytics. Review Reports Flyway upgrades against the active QA schema. Prepare n8n PostgreSQL, signing keys, runners and private HTTPS readiness before enabling delivery. The outbox remains paused. HM-45 certificate monitoring requires its separately approved scheduler and notification destination.
5. Rollback uses prior approved digests and verified routing. Reconcile the prior ECS revision through an approved full plan and verify runtime evidence. Once a migration writes new data, use the applicable database recovery procedure. Retain source release manifests, artifacts and sanitized measurements for the approved rollback window.

## HM-39 local inputs

| Count | Paths | Classification |
|---:|---|---|
| 7 | Draft Reports schema and six fixtures listed in HM-48 | Obsolete for delivery. HM-41 replaced these with the canonical v1/v2 contract. |
| 1 | `infrastructure/terraform/stacks/platform/search-qa-ecs.tf` | Superseded by the reusable HM-44 projection ECS module. |
| 1 | `infrastructure/terraform/stacks/platform/postgres-rds.tf` | Required connectivity capability already integrated through HM-44 service-specific RDS security group rules. |
| 3 | `compose.yaml`, `scripts/local-task.mjs`, `services/search-service/project.json` | Local Search convenience and Nx registration still require coordination. No deployment dependency on these local drafts. |
| 1 | `scripts/provision-rds-databases.py` | Service-specific database provisioning remains required. Review the draft against the approved RDS roles and existing runner before publishing an interface. |

## Review and validation inventory

Suggested blocks are affected CI and secret scans, QA candidate and immutable production gates, Terraform drift checks, and regression tests with the runbook. Local acceptance covers path selection, scope isolation, digest/runtime mismatch, absent and stale evidence, Terraform plan rejection and legacy promotion/rollback logic. Actions and live promotion evidence remain pending the PR and approved QA window.

Local verification passed actionlint, the six targeted Python tests, the canonical schema validator, eight n8n unit tests, the Linux release, promotion and deployment shell assertions, Terraform formatting/validation and the mocked Identity plan check. GitHub-hosted QA suites and protected environment gates were not executed during this review.
