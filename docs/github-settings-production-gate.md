# Production Approval Gate - GitHub Settings

- Ticket: HM-22. Branch policy and increments added on 2026-12-14.
- Related: ADR 0007 (automated CI/CD pipelines), `deploy-prod.yml`

This document describes the Production promotion approval model for HuellaMap:
what the workflow code enforces, what must be configured in GitHub (admin-side),
how the two layers interact, and which limitations apply depending on the
repository's GitHub plan.

## Model

A Production deployment always comes from a pull request `qa -> prod` that is merged
with an APPROVED review verdict. Merging does not deploy. The owner then dispatches
`deploy-prod.yml` on `prod` with the exact QA release ID. The workflow re-proves, in its `promotion-gate` job, that the commit it
is running on is exactly the merge commit of that approved, merged pull
request:

1. find the pull request whose `merge_commit_sha` equals `GITHUB_SHA`;
2. compute the effective review verdict
   (`scripts/lib/promotion.sh: promotion_reviews_verdict`);
3. enforce base `prod`, head `qa`, `merged: true`, verdict `APPROVED`, and
   `merge_commit_sha == GITHUB_SHA` (`promotion_gate_check`).

Because the gate compares SHAs exactly, a `workflow_dispatch` (or any other
manual trigger) on any commit other than an approved `qa -> prod` merge commit
fails closed before any Production secret or artifact is touched.

The same job requires the `prod` environment to have a reviewer, self-review prevention and restricted
branches. GitHub creates a missing environment without protection, so the workflow checks before using it.

## Branch policy

`scripts/branch-policy.sh`, run by the `Validate Branch Policy` check:

| Source | Target | Title |
| --- | --- | --- |
| `feature/HM-<n>-slug` | `dev` | `HM-<n>: text` |
| `fix/`, `docs/`, `maintenance/` + `HM-<n>-slug` | `dev` | `HM-<n>: text`, same key |
| `fix/`, `docs/`, `maintenance/` + `slug` | `dev` | `fix:`, `docs:`, `maintenance:`, `ci:`, `chore:`, `build:`, `test:` or `refactor:`, with an optional scope |
| `dev` | `qa` | any |
| `qa` | `prod` | any |
| `release/prod-<NN>-slug`, when authorized | `prod` | `PROD <NN>: text`, same number |

**Authorizing an increment.** The owner sets the repository variable `PROD_RELEASE_BRANCH` to the exact
branch name. One increment is allowed at a time. While the variable is empty, every `release/*` branch is
rejected. Clear it after the merge.

## Incremental promotion

An increment brings reviewed QA content to `prod` in slices. It is a code merge, not a release.

- Every path it changes must be byte-identical to `qa`, including file modes and deletions
  (`scripts/release-increment.py`).
- Unit, Functional, Load and End-to-End Tests run on its exact merge tree. The same four gates verify that run.
- A service joins Functional, Load and End-to-End Tests once its `Dockerfile` is in the tree, and the web once
  `frontend/index.html` is. Before that only unit tests run. The check summary lists what is not covered.
- It has no live QA acceptance and no release seal. `release-evidence.py` still accepts only the full scope,
  and `promotion_gate_check` accepts only `qa`, so an increment can never be deployed.

## Workflow-code controls (in the repository)

| Control | Where | Effect |
| --- | --- | --- |
| Manual start only | `deploy-prod.yml` trigger | No push or merge starts a deployment; the release ID must match the approved revision |
| Protected environment check | `promotion_environment_check` | Fails if `prod` is missing or unprotected |
| Exact merge-SHA gate | `deploy-prod.yml` `promotion-gate` job | Manual triggers on non-approved commits abort |
| Review verdict aggregation | `scripts/lib/promotion.sh` | Latest state per reviewer wins; `CHANGES_REQUESTED` blocks |
| Environment gating on deploy jobs | `environment: prod` on `resolve-qa-release`, `promote-images`, `deploy`, `finalize` | GitHub waits for environment approval before the job starts |
| Fail-closed exact release selection | `scripts/lib/release.sh: release_select_exact` | Only the reviewed QA revision can be promoted |
| Account guard | `reusable-deploy.yml` | Refuses to deploy when caller identity ≠ expected account |
| Pinned third-party actions | all workflows | Full commit-SHA pins with release comments |

Workflow code is versioned and reviewed like any other code; it does **not**
protect against a repository administrator editing the workflow itself.

## Admin-side controls (GitHub settings, not in the repository)

These require repository administration rights and must be configured once per
repository. They cannot be expressed as code in this repository.

### 1. Branch protection / ruleset for `prod`

- Require a pull request before merging (no direct pushes to `prod`).
- Require at least 1 approving review (raise to 2 if the team grows).
- Require status checks to pass (at minimum the `ci.yml` checks).
- Restrict who can push to `prod` (no bypass for admins, or at least
  require review for admin pushes if the plan allows).

### 2. GitHub Environments

`scripts/bootstrap-github-environments.py --repository <owner/name>` lists the four environments, secrets and
variables that the workflows need and reports what is missing. With `--apply --reviewer <login>` it creates the
missing environments, already protected. It does not change existing ones or handle secret values.

The two deployment environments are:

| Environment | Required reviewers | Deployment branches/tags | Secrets |
| --- | --- | --- | --- |
| `qa` | none | `qa` (selected branches: `qa`) | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN` |
| `prod` | at least 1 required reviewer, self-review prevented | `prod` (selected branches: `prod`) | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN` |

Notes:

- Environment protection rules are evaluated by GitHub **before** jobs bound to
  that environment start, so the `prod` reviewer approval gates every job that
  touches Production secrets - independently of the workflow-level gate.
- Secrets are per environment, which enforces "no credential ever crosses
  accounts": the `qa` secrets are only usable by jobs with `environment: qa`.
- Populate the secrets with
  `./scripts/refresh-aws-credentials.ps1 -Environment <qa|prod> -Scope both`
  (values are piped to `gh secret set` on stdin; they never appear in argv).

### 3. Actions permissions

- Settings -> Actions -> General: allow actions to read and write repository
  contents as needed by the workflows; "Require approval for first-time
  contributors" is recommended for fork PRs.
- Workflow permissions: read-only default is fine; `deploy-qa`/`deploy-prod`
  need `contents: write` (release/commit comments) and `id-token` is not used.

## Mandatory quality gates (Unit, Functional, Load, E2E)

The professor requires **four mandatory quality gates** to succeed in CI/CD
**before production promotion**:

| # | Gate | Required check on the `dev -> qa` PR | Required check on PRs to `prod` |
| --- | --- | --- | --- |
| 1 | Unit tests | `Unit Tests` | `Unit Tests Gate` |
| 2 | Functional tests | `Functional Tests` | `Functional Tests Gate` |
| 3 | Load tests | `Load Tests` | `Load Tests Gate` |
| 4 | E2E tests | `End-to-End Tests` | `E2E Tests Gate` |

For a release, the tests run once, on the `dev -> qa` PR, against the exact candidate (ADR 0007
decision 13). Deploy QA verifies that evidence and adds live acceptance. The
`qa -> prod` gates and Deploy Production verify the sealed evidence again.

Branch protection for `qa` and for `prod`:

- Require a pull request before merging, with 1 approval. Dismiss stale
  approvals when new commits are pushed.
- Require status checks to pass. Require branches to be up to date before
  merging. Do not allow bypass, including for administrators.
- Required checks on `qa`: `Validate Branch Policy`, `Secret scan`,
  `Repository validation status`, `Unit Tests`, `Functional Tests`,
  `Load Tests`, `End-to-End Tests`.
- Required checks on `prod`: `Validate Branch Policy`, `Secret scan`,
  `Repository validation status`, `Resolve approved QA evidence`,
  `Unit Tests Gate`, `Functional Tests Gate`, `Load Tests Gate`,
  `E2E Tests Gate`.

Rules:

- The QA pre-deployment job runs Reports Service unit/PostGIS API tests, real
  Keycloak integration, CI/CD regressions, credential tests, Compose validation,
  and frontend checks when present. The post-deployment jobs run the read-only
  20-VU/60-second load test and authenticated PKCE/API E2E.
- `Deploy QA` binds `unit`, `functional`, `load`, and `e2e` as passed only after
  all required jobs succeed, and records the source commit, release id, and
  workflow run id in the validated immutable release manifest.
- If deployment or either post-deployment gate fails, the QA workflow attempts
  to restore the previously active release; a missing previous release or a
  failed restore is reported as an error.
- **Missing mandatory tests must never be treated as successful production
  readiness.** Skipped jobs and "not applicable" notices are not passes.
  `deploy-prod.yml` validates all four gates and confirms the matching QA run
  succeeded for the exact approved source commit before copying any artifacts.
- Add the check names above as **required status checks** on `qa` and
  `prod` (branch protection / ruleset, step 1 above). Promotion also fails
  closed in workflow code if the validated QA release/run is missing or fails
  commit binding, so branch protection is an additional control rather than
  the sole quality gate.

## Layer interaction

| Scenario | Outcome |
| --- | --- |
| Both layers configured (recommended) | Merged, approved PR + environment approval -> promotion proceeds |
| Workflow gate only (no environment reviewers) | Nothing is deployed: the environment check fails closed |
| Increment merged to `prod` | Nothing is deployed, and a dispatch on that commit is rejected |
| Environment reviewers only (workflow edited/disabled) | GitHub still demands reviewer approval, but nothing proves the running commit is the reviewed merge commit |
| Admin bypasses branch protection and pushes directly | Direct push to `prod` has no `merge_commit_sha`; the SHA gate fails closed (promotion cannot start) unless the admin also edits the workflow |

Both layers are therefore documented and both are required in practice:
workflow code proves *what* is being promoted, environment/branch settings
decide *who* may promote.

## GitHub plan limitations and alternatives

- **Environment required reviewers** are available for public repositories on
  GitHub Free. For **private** repositories on the Free plan, required
  reviewers and deployment-branch rules may require GitHub Pro/Team - verify
  against the current GitHub pricing/docs before relying on them.
- If required reviewers are unavailable, use these alternatives (in order of
  preference):
  1. keep the repository public (student/academic context) and use free
     environment protection;
  2. use repository **rulesets** (available more broadly) to enforce the PR +
     approval requirements on `prod`;
  3. as a last resort, keep the workflow SHA gate as the primary control and
     document a manual, out-of-band second approval (e.g. a recorded sign-off
     in the PR description) - this is weaker and must be stated as such in the
     release records.
- **Rulesets vs classic branch protection**: both can enforce "require PR +
  N approvals + status checks"; rulesets additionally support bypass lists.
  Either is acceptable as long as direct pushes to `prod` are blocked.
- This repository cannot configure any of the above for you: GitHub settings
  live outside git. After merging HM-22, a repository administrator must apply
  this checklist and record the resulting configuration in the ticket.

## Verification checklist (admin, read-only)

1. `gh api repos/{owner}/{repo}/branches/prod/protection` returns protection
   (or the equivalent ruleset entry).
2. `gh api repos/{owner}/{repo}/environments/prod` shows required reviewers
   and the branch policy; `.../environments/qa` shows no reviewers.
3. `gh secret list --env prod` lists exactly the three AWS secrets (names
   only).
4. A test `workflow_dispatch` of `deploy-prod.yml` on a non-merge commit is
   rejected by the `promotion-gate` job with the SHA-gate error.
