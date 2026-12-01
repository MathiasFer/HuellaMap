# Production Approval Gate - GitHub Settings

- Ticket: HM-22
- Related: ADR 0007 (automated CI/CD pipelines), `deploy-prod.yml`

This document describes the Production promotion approval model for HuellaMap:
what the workflow code enforces, what must be configured in GitHub (admin-side),
how the two layers interact, and which limitations apply depending on the
repository's GitHub plan.

## Model

Promotion to Production is always a pull request `qa -> prod` that is merged
with an APPROVED review verdict. The `deploy-prod.yml` workflow then runs on
the merge commit and re-proves, in its `promotion-gate` job, that the commit it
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

## Workflow-code controls (in the repository)

| Control | Where | Effect |
| --- | --- | --- |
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

Create two environments with exactly these names (they match the workflow
`environment:` keys):

| Environment | Required reviewers | Deployment branches/tags | Secrets |
| --- | --- | --- | --- |
| `qa` | none | `qa` (selected branches: `qa`) | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN` |
| `prod` | at least 1 required reviewer | `prod` (selected branches: `prod`) | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN` |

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

| # | Gate | Expected CI job (future) |
| --- | --- | --- |
| 1 | Unit tests | part of the service build job |
| 2 | Functional tests | part of the service build job |
| 3 | Load tests | dedicated load job |
| 4 | E2E tests | dedicated E2E job |

Rules:

- The tests themselves are implemented in the subsequent microservice and
  integration tickets - HM-22 only defines the requirement.
- **Missing mandatory tests must never be treated as successful production
  readiness.** While a gate does not exist (or fails), pipelines may still
  build and deploy to QA, but production readiness is explicitly **NOT**
  achieved. The "not applicable" notices in `ci.yml` and the warning in the
  `deploy-prod.yml` promotion gate state exactly this on every run.
- When the four jobs exist, add them as **required status checks on `prod`**
  (branch protection / ruleset, step 1 above) so a PR cannot merge - and
  therefore `deploy-prod.yml` cannot start - unless all four gates pass.
  This repository-side enforcement is the administrative follow-up to this
  checklist and must be completed before the first real production promotion.

## Layer interaction

| Scenario | Outcome |
| --- | --- |
| Both layers configured (recommended) | Merged, approved PR + environment approval -> promotion proceeds |
| Workflow gate only (no environment reviewers) | Manual `workflow_dispatch` on a non-approved commit is still rejected by the SHA gate; an approved merge commit starts without a second human confirmation |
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
