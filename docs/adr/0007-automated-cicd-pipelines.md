# ADR 0007: Automated CI/CD Pipelines and Environment Promotion

- Status: Accepted
- Date: 2026-11-30
- Ticket: HM-22
- Related: HM-16 (networking), HM-17 (load balancer), HM-18 (QA/PROD environments),
  HM-19 (Amazon ECR), HM-20 (compute and Auto Scaling), HM-21 (persistent data),
  ADR 0001 (single codebase), ADR 0004 (container registry), ADR 0005 (compute tier),
  ADR 0006 (persistent data), ADR 0006 Docker Compose migration conventions

## Context

HuellaMap deploys one codebase into two isolated AWS Academy accounts (QA
`485209667102`, Production `911352156609`) with an immutable ECR repository per
service, a single Terraform stack per environment, and an Auto Scaling group per
environment. Branch policy already enforces `feature/* -> dev -> qa -> prod`
pull requests.

CI/CD must satisfy the following hard constraints:

1. No credential may ever cross accounts. Production credentials exist only as
   GitHub environment secrets for `prod`; QA credentials only for `qa`.
2. Promotion from QA to Production must be a pure artifact promotion: the exact
   image content verified in QA must be what runs in Production.
3. AWS Academy IAM boundaries forbid new roles; deployments therefore reuse the
   existing `LabRole` (SSM, ECR pull) and the `voclabs` CI user (ECR push, SSM,
   Auto Scaling and ELB describe).
4. The microservices are not implemented yet (`services/*` are placeholders),
   so pipelines must report "not applicable" explicitly instead of fabricating
   releases or tests. The application catalog for Sprint 1 is `identity-service`
   and `reports-service` only.
5. EC2 user data is capped at 16 KiB (raw, before Base64); the instance must
   still be able to bootstrap itself from the last known-good release on every
   launch.
6. Production promotion must require an explicit approval gate that
   `workflow_dispatch` cannot bypass, and must promote the exact QA revision
   that was reviewed - not an ancestry heuristic.
7. The QA host must expose the canonical host
   `https://qa.huellamap.dynv6.net` (TLS terminates at the QA ALB) with routing `/` (frontend), `/auth/` (Keycloak), `/api/reports/`
   (Reports) and `/health` (entry healthcheck), without hardcoding URLs in
   application source.
8. Production promotion requires four mandatory quality gates to succeed in
   CI/CD first: **Unit, Functional, Load and E2E** tests. The tests are
   implemented in the subsequent microservice and integration tickets; until
   they exist and pass, production readiness must never be claimed - a
   missing mandatory test is a failure condition for readiness, never a
   success.

## Decision

1. **Five new workflows; existing workflows preserved.**

   - `ci.yml` - pull requests to `dev`/`qa`/`prod`: `bash -n`, PowerShell parser
     checks, the `tests/cicd` suites, `docker compose config` on real Compose
     files, an explicit "not applicable" notice for the Java/service jobs until
     those assets exist, and a dormant `frontend` job that activates only when
     `frontend/package.json` plus a lockfile exist (currently the directory
     holds only `.gitignore`/`.gitkeep`, so CI reports not-applicable). No AWS
     credentials are exposed to PR workflows.
   - `deploy-qa.yml` - push to `qa` (or manual dispatch): builds each service
     Dockerfile, pushes `<account>.dkr.ecr.../huellamap/<service>:<sha>`,
     reuses an existing immutable tag when present, optionally builds the
     frontend, uploads `frontend.tgz` to the QA frontend bucket and binds
     `frontend: {bucket, key, sha256}` in the manifest, writes a release
     manifest, calls the reusable deploy with the canonical QA public URL,
     then marks the release validated and publishes the SSM release pointers.
     Guard: refuses to run from any ref other than `refs/heads/qa`.
   - `reusable-deploy.yml` (`workflow_call`) - account guard, ASG-only instance
     discovery (`InService` + `Healthy`), SSM Run Command transport of the deploy
     and verify scripts, bounded polling for every remote command, and ALB
     target-health verification through `DescribeTargetHealth`. Optional
     `public_url` input is forwarded to the deploy as `--public-url`.
   - `deploy-prod.yml` - manual dispatch on `prod` with the exact release ID: runs the `promotion-gate` job (see
     decision 5), resolves the exact QA release for the approved head commit,
     rewrites its environment to `prod`, exports the QA images and the QA
     frontend artifact as workflow artifacts, re-pushes the images to the
     Production registry (digest verified) and publishes the frontend to the
     Production frontend bucket (checksum re-verified), then deploys and
     finalizes the release pointers. Fails closed on any digest or checksum
     mismatch.
   - `rollback.yml` - manual dispatch: redeploys the `previous` release through
     the same reusable deploy and swaps the SSM pointers afterwards
     (`release_pointer_plan`).

   `terraform.yml` and `branch-policy.yml` are untouched. Every third-party
   action is pinned to a full commit SHA with the release in a comment.

2. **Release manifests live in SSM Parameter Store (non-sensitive).**
   Per environment: `/huellamap/<env>/app/releases/<release_id>` (immutable,
   `validated: true` only written after deploy + verify succeeded),
   `.../releases/active` and `.../releases/previous` (mutable pointers holding a
   release id). The manifest carries `schema`, `environment`, `release_id`,
   `source_commit`, `source_ref`, `created_at`, `validated`, `validated_at`,
   `services[]` (`name`, `repository`, `tag`, `digest`) and, when the release
   ships a frontend, an optional `frontend` object (`bucket`, `key`, `sha256`)
   binding the exact static artifact. Validation
   (`scripts/lib/release.sh`) fails closed on schema/environment/commit/digest
   problems, on a malformed `frontend` binding, and on secret-like keys,
   because manifests must stay safe to store and display.
   `ParameterNotFound` on boot means "no active release" and is not
   an error.

3. **Cross-account promotion without cross-account credentials.**
   The QA job pulls each image by digest, `docker save`s it, and uploads the
   archives as workflow artifacts. The Production job `docker load`s them,
   pushes them under the same content, and asserts that the resulting ECR digest
   equals the digest recorded in the QA manifest (image digests are
   content-addressed and therefore identical across registries). The promoted
   manifest copy has its `environment` rewritten to `prod`; provenance remains
   in `source_commit`/`source_ref` (`refs/heads/qa`).

4. **Fail-closed exact release selection.**
   Production promotion resolves the QA head commit of the merged pull request
   (`promotion-gate` job) and calls `release_select_exact`, which selects only
   releases whose `source_commit` EQUALS that approved revision - Git merge
   commit SHA differences are irrelevant. Candidates are scanned from the QA
   SSM release parameters; the function fails closed when: no candidate exists
   (missing), no validated release exists for the exact commit (missing), the
   newest release for that commit is unvalidated (incompatible), or validated
   matches disagree on content binding - sorted image digests plus
   `frontend.sha256` (ambiguous). Identical duplicate releases of one commit
   are allowed (ECR immutable tags); the newest `created_at` wins.

5. **Production approval gate.**
   The first job of `deploy-prod.yml` (`promotion-gate`, no environment
   protection attached) locates the pull request whose `merge_commit_sha`
   equals `GITHUB_SHA`, collects its reviews, computes the effective verdict
   with `promotion_reviews_verdict` (each reviewer's latest
   APPROVED/CHANGES_REQUESTED wins; DISMISSED clears; COMMENTED/PENDING never
   count), and runs `promotion_gate_check`: base `prod`, head `qa`,
   `merged: true`, verdict `APPROVED`, merge SHA exactly equal to the
   workflow's `GITHUB_SHA`. Every condition must hold or the promotion aborts
   before any Production secret or artifact is touched, so a manual
   `workflow_dispatch` on any other commit cannot bypass the approved pull
   request.

6. **Instance-side transport and discovery.**
   Instances are discovered exclusively from the Auto Scaling group - never by
   hard-coded instance ids - so scaling events cannot deploy to stale targets.
   `scripts/deploy-services.sh` and `scripts/verify-deployment.sh` are shipped as
   gzip+Base64 payloads inside `AWS-RunShellScript` commands and written under
   `/opt/huellamap/app/`. Every remote command is polled with a hard deadline;
   failures print the captured stdout/stderr. Concurrent deploys are serialized
   with `flock` on the instance. Before any image pull, the instance-side
   script verifies that the EC2 role resolves to the account assigned to the
   selected environment, obtains a short-lived ECR token with
   `aws ecr get-login-password`, and passes it to `docker login` via
   `--password-stdin`. Login and Compose run as the same instance user and use
   the same private Docker configuration directory; Compose pulls the
   manifest-pinned digests before `up --pull never`. Authentication failures
   stop deployment without printing credentials.

7. **Bootstrap from the active release on launch.**
   The compute user-data template (`modules/compute/templates/user-data.sh.tftpl`)
   embeds `release.sh`, `deploy-services.sh` and the static Nginx entry config
   (`templates/huellamap-nginx.conf`) via `base64gzip` (measured rendered
   payload ~15.9 KiB, inside the 16 KiB raw limit), writes the Nginx config to
   `/etc/nginx/conf.d/huellamap.conf` (only when absent, so an instance keeps
   its running config), starts `nginx`, verifies `127.0.0.1:8080/health`
   locally, authenticates to ECR, and runs
   `deploy-services.sh --environment <env> --from-active`: the deploy lock is
   acquired FIRST and only then is the active release read from SSM, so a boot
   can never race an overlapping SSM deployment; a missing active release is a
   successful no-op that leaves the placeholder page in place. Applying this
   change creates a new launch template version; existing instances are
   replaced only by a Terraform-driven instance refresh.

8. **Service catalog, Nginx entry, and Compose conventions.**
   `service_catalog_entry` maps each known service to a LOOPBACK-ONLY host
   port, container port, and health path: `identity-service 8081 8080
   /auth/realms/master/.well-known/openid-configuration` (prefixed with
   `/auth` because Keycloak runs with `KC_HTTP_RELATIVE_PATH=/auth`; the
   proxy preserves the URI), `reports-service 8082 8080
   /actuator/health`. `search-service` is deferred and absent from the catalog
   (its ECR repository and Elasticsearch infrastructure remain). The host
   Nginx entry point on port 8080 is the only published surface - it listens
   on all interfaces (`listen 8080` / `listen [::]:8080`) so the existing ALB
   reaches it through the EC2 private network interface, while only the
   backend services are loopback-bound: it answers
   `/health`, redirects `/auth` and `/api/reports` (no trailing slash) to
   their canonical forms, proxies `/auth/` to Keycloak on `127.0.0.1:8081`
   (path preserved for `KC_HTTP_RELATIVE_PATH=/auth`), proxies
   `/api/reports/` to `127.0.0.1:8082`, and serves the frontend SPA from
   `/opt/huellamap/www` with `try_files ... /index.html` fallback. The
   generated `compose.yaml` uses an explicit project name
   (`huellamap-<env>-app`), digest-pinned images, loopback-only `ports`
   (`127.0.0.1:<loopback>:<container>`), `restart: unless-stopped`,
   `SPRING_PROFILES_ACTIVE`, optional `HUELLAMAP_PUBLIC_URL` (from
   `--public-url`, no URLs hardcoded in application source), JSON log
   rotation (10 MiB x 3), and an optional `env_file` populated from
   `/huellamap/<env>/app/secrets/<service>` when that parameter exists
   (values are never printed).

9. **Credential hygiene.**
   `scripts/refresh-aws-credentials.ps1` validates candidate credentials with
   STS against the expected account before writing anything, updates the local
   INI file in place (UTF-8 without BOM, never `aws configure set`, so secrets
   never appear in process argv), and - with `-Scope both` - upserts the three
   GitHub environment secrets through `gh secret set NAME --env ENV` with the
   value piped on stdin (never `--body`, never argv; GitHub stores the value
   encrypted instead of via the plaintext secrets REST API). `-FromProfile`
   reuses the credentials already stored in the local profile
   (`Get-AwsProfileCredentials`). Local and GitHub updates are ordered so a
   `gh` failure leaves a clear, retryable state without printing values.

10. **Concurrency and idempotency.**
    `deploy-qa` and `deploy-prod` each serialize with a dedicated concurrency
    group (`cancel-in-progress: false`); rollback shares the deploy group of
    the target environment so it can never race a deployment. Finalize
    re-uploads of the release manifest are idempotent (content compared with
    `validated_at` excluded) and refuse to overwrite an existing immutable
    release parameter with different content. The instance-side
    `--from-active` path serializes boots and SSM deployments with `flock`
    before reading the active pointer.

11. **Frontend static hosting (prepared, dormant).**
    A new `modules/frontend-s3` Terraform module creates one private,
    versioned, AES256-encrypted, TLS-denying S3 bucket per environment named
    `${project_name}-frontend-${env}-${account_id}` (wired into the stack but
    not applied). `ci.yml` and `deploy-qa.yml` detect a real
    `frontend/package.json` + lockfile before building (npm/yarn/pnpm); with
    the current placeholder frontend the jobs report not-applicable. When a
    frontend exists, QA builds it, uploads `releases/<sha>/frontend.tgz` plus
    its sha256 to the QA bucket, binds it in the manifest, and the instance
    syncs it into `/opt/huellamap/www` (checksum-verified, atomic swap, `.release`
    marker). Production never rebuilds: it copies the QA artifact to the
    Production bucket and re-verifies the checksum. The canonical QA URL is
    `https://qa.huellamap.dynv6.net` (HTTPS terminates at the QA ALB).

12. **Mandatory quality gates before production promotion.**
    Four quality gates must succeed in CI/CD before any production promotion:
    **Unit, Functional, Load and E2E** tests. They are implemented in the
    Deploy QA workflow: Unit/Functional gates run before deployment, then
    read-only Load and authenticated API E2E gates run against the candidate.
    A release is marked validated and made active only after all four pass.
    Production promotion checks the immutable manifest and successful QA run
    for the exact approved commit. Missing or skipped gates never count as
    passes; branch protection should also require the QA gate jobs (see
    `docs/github-settings-production-gate.md`).

    *Amended by decision 13 (HM-38): the four categories now run before the
    `dev -> qa` merge, not inside Deploy QA.*

13. **Test placement correction (HM-38): pre-merge candidate tests, post-merge
    consumption.** The four categories ran inside Deploy QA after the merge, so
    a `dev -> qa` pull request showed no Unit/Functional/Load/End-to-End checks
    and could not be protected by them. Corrected flow:

    | Stage | Workflow | What runs |
    | --- | --- | --- |
    | feature -> `dev` PR | `ci.yml`, `branch-policy.yml` | Lightweight static checks only. |
    | `dev -> qa` PR | `qa-candidate.yml` | Builds the release candidate once (four service images saved as archives, web bundle, `candidate.json` with tree, head SHA, image config digests and archive/bundle SHA-256). Four separately required jobs: **Unit Tests**, **Functional Tests**, **Load Tests** and **End-to-End Tests**. Load and End-to-End run against that exact candidate in a disposable environment (`tests/ephemeral/compose.yaml`, `scripts/candidate-stack.sh`): Keycloak, Reports, Search, Analytics, Kafka, PostgreSQL, Elasticsearch, S3-compatible storage and the web bundle behind a TLS gateway, with disposable accounts. No AWS credentials. |
    | push to `qa` | `deploy-qa.yml` | **Verify approved candidate evidence**: the `qa` head must be the merge commit of one merged `dev -> qa` PR; its successful QA Candidate attempt must cover that PR head, the merge tree, and all four jobs in the same attempt. Then it loads the tested archives (no rebuild), pushes the changed ones, and checks that each ECR image config digest equals the tested one. It reuses the tested web bundle, deploys, verifies health and serving tasks, runs **Live Load Acceptance** and **Live E2E Acceptance**, and rolls back on failure. The seal binds `quality_gates.candidate` (run, attempt, tree, head, `candidate.json` SHA-256, image config digests and web bundle SHA-256) and the live acceptance results. |
    | `qa -> prod` PR | `prod-promotion-gates.yml` | **Unit Tests Gate**, **Functional Tests Gate**, **Load Tests Gate** and **E2E Tests Gate** verify the sealed QA evidence of the PR head and the matching candidate attempt. Nothing is rebuilt or rerun. |
    | dispatch on `prod` with the exact release ID | `deploy-prod.yml` | Revalidates the SSM manifest against the sealed artifact, the Deploy QA run and the candidate run (`scripts/select-qa-release.sh`), reruns the four gates, then promotes the exact QA digests. |

    Evidence is rejected when the candidate attempt, PR head, merge tree,
    image config digest or web bundle checksum does not match, when the
    successful jobs come from a different attempt, or when the 30-day window
    has passed. Pre-merge results are reported separately from live QA
    acceptance. A Search or Analytics digest changes only through the
    protected QA ECS Terraform release. Deploy QA checks the candidate binding
    but never activates those services itself.

## Consequences

- The stack must be re-applied (QA first) before any deploy can succeed:
  the launch template change only affects newly launched instances, and the QA
  Auto Scaling group currently reports zero `InService` instances, which the
  deploy job treats as a hard failure. The `frontend_s3` module only computes
  the deterministic bucket name: the bucket itself is provisioned by
  `bootstrap\bootstrap-frontend.ps1` because the AWS Academy SCP denies
  `s3:GetBucketObjectLockConfiguration` (the provider calls it when reading
  `aws_s3_bucket`), and apply creates only the bucket policy.
- Nginx becomes the permanent entry point on port 8080: the placeholder page
  is only written when no frontend release has been synced, and the ALB target
  health check (`/health` or `/`) is answered by the embedded Nginx config, so
  target health no longer depends on a service claiming port 8080.
- Production promotion requires a merged `qa -> prod` pull request with an
  APPROVED effective verdict; environments must be configured as GitHub
  Environments with required reviewers (see
  `docs/github-settings-production-gate.md`). Workflow code enforces the gate;
  repository/environment settings are admin-side controls - both layers are
  documented because neither alone is sufficient against a repo admin.
- Production readiness requires all four mandatory quality gates (Unit,
  Functional, Load, E2E) to pass for the exact QA release. A failed post-deploy
  gate triggers an attempt to restore the previously active QA release; the
  release pointer is not advanced.
- ECR image tags are immutable, so re-running a QA build for the same commit
  reuses the existing digest; release ids still differ per run, and SSM keeps
  one manifest per release id. Duplicate releases of one commit are only
  promotable when their content bindings match.
- Service secrets are optional parameters; services without a parameter deploy
  without an `env_file`. Malformed secret lines abort the deploy.
- Rollback re-activates `previous` and moves the broken release into
  `previous`; double rollback therefore returns to the broken release, so
  operators should roll back at most once and then fix forward.
- Java build, image validation, and Compose validation jobs currently report
  "not applicable" and will activate automatically once `services/*` assets
  exist; the frontend jobs activate once `frontend/package.json` exists; the
  same pipelines carry the future unit/integration test gates.
- n8n remains disabled by default; Reports Service events stay in the
  PostgreSQL outbox until the n8n event flow is explicitly enabled.
