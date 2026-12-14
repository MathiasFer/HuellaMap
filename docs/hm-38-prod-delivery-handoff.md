# HM-38 handoff: QA state, PROD delivery strategy and next steps

Last update: 2026-12-14. Owner decisions and observed facts only. Nothing here is a claim of validation beyond the linked runs.

## 1. Current state

**Active QA release:** `qa-a3c8457152b5-49211302461-1`.
- **Source:** `qa` at `a3c8457`.
- **Evidence:**
  - [Deploy QA run 49211302461](https://github.com/MathiasFer/HuellaMap/actions/runs/49211302461): ECS readiness, deploy, serving tasks, live Load, live E2E, seal and activation, all passed.
  - [QA Candidate run 49205647116 attempt 2](https://github.com/MathiasFer/HuellaMap/actions/runs/49205647116/attempts/2): Unit, Functional, Load and E2E, all passed.
  - [Terraform release run 49210660776](https://github.com/MathiasFer/HuellaMap/actions/runs/49210660776).
- **Rollback pointer:** SSM `previous` = `qa-df6182fed0f7-46753490238`.

**PROD:** untouched. `prod` = `ea61289` (initial monorepo). No PROD Terraform plan or apply has ever been reviewed.

**Native packages:** the web app, the debug APK and the unsigned Windows EXE **launch** against `https://qa.huellamap.dynv6.net`. Functional acceptance on these clients has **not** been done.

## 2. PROD pull requests: what happened and why

| PR | State | Reason |
|---|---|---|
| #144 `qa`→`prod` | Closed | ~90k lines (247 commits, 102 PRs). The reviewer will not review the whole project in one PR. |
| #145 `prod-review/01-platform-foundation`→`prod` | Closed | HM-14..21 infrastructure only. No Unit, Functional, Load or E2E evidence. |
| #146 `release/qa-df6182fed0f7`→`prod` | Open, review only | Smallest checkpoint with evidence for all four categories on the same tree ([Deploy QA run 46753490238](https://github.com/MathiasFer/HuellaMap/actions/runs/46753490238)). Still 202 files / +24,242 lines (about 5.4k Terraform, 3.3k Reports, 2k workflows, 2k `package-lock.json`). Fails Branch Policy (only `qa`→`prod` is allowed). |

### Why no smaller validated PROD PR is possible today

- **Only two validated checkpoints exist:**
  - `df6182f` (validated by run 46753490238);
  - `a3c8457` (the current release).
  Every other `qa` commit failed Deploy QA: runs 46589930328, 46593063700, 46594740203, 46597277546, 46601118714, 46746725258, and the HM-38 fix cycles.
- **A smaller subset is a new source tree.** It has no test evidence of its own, and reusing evidence from another tree is not allowed. Validating it needs a full cycle: candidate, deploy and live gates.
- **Branch Policy** (`.github/workflows/branch-policy.yml`) accepts only `qa` heads into `prod`. `prod-promotion-gates.yml` (present only from #101 onward) also requires a `qa` head. An intermediate release branch cannot pass without a policy change through `dev`→`qa`.
- **Merging into `prod`** triggers `deploy-prod.yml` on push. Any merge is a PROD deployment.

## 3. Known defects in the CI/CD (observed, with cause)

| Defect | Evidence and cause |
|---|---|
| **Every non-digest change rebuilds all four images** | `qa-candidate.yml` always builds every service. Images are not reproducible. |
| **Even a CI-only change needs the full cycle** | Promotion → stage-only Deploy QA → digest-pin PR → its promotion → Terraform apply → Deploy QA. #140 (a one-line verifier fix) needed 4 PRs, 1 apply and 5 workflow runs. |
| **Rollback does not move ECS** | The "Restore active release" job restores EC2 and the SSM pointer; `verify-qa-runtime.py` then fails (runs 49192740873 and 49197010974). |
| **Flyway is disabled on Reports ECS** | `SPRING_FLYWAY_ENABLED=false`. QA V4–V8 were applied manually, with approval and a snapshot. There is no pipeline step for this. |
| **Validators duplicate each other's assumptions** | The route shape lives in Terraform, `check-qa-ecs-release-plan.py` and `verify-qa-runtime.py`. #136 changed two of them, and #140 had to fix the third. |
| **Plan artifact name embeds the run attempt** | `qa-ecs-plan-${run_attempt}`: re-running only the apply job cannot find the plan. |
| **Native APK build** | It is affected by Maven Central HTTP 429 (also seen in Functional Tests). There is no dependency cache or mirror. |
| **Secret scan on the `prod`..`qa` range** | 2 gitleaks findings, not yet classified. |

## 4. Plan for 2026-12-15, in priority order

### 4.1 CI/CD redesign: one PR to `dev`, then one promotion cycle

1. **Change classification:** `scripts/affected-components.py` already classifies paths. Classify every change as application (per service), infrastructure or CI/CD-only.
   - A CI/CD-only change must not rebuild images, must not need digest PRs and must not run a Terraform apply.
   - It still runs the four categories against the **unchanged** approved images.
2. **Reuse images by build-input identity:** compute a digest of each service's build inputs (service directory, Dockerfile, build arguments and the shared contracts it uses).
   - When it matches an approved image, reuse that image's ECR digest instead of building again.
   - The release manifest records the input digest, for traceability.
3. **Digest pins:** derive the pins from the approved manifest at apply time (checked by the existing plan checker), instead of separate `env.tfvars` PRs. Keep the protected apply.
4. **Intermediate release branches:** allow `release/qa-<sha12>` → `prod` in `branch-policy.yml` and `prod-promotion-gates.yml`. Accept it **only** if a sealed, validated QA manifest exists for that exact head SHA.
5. **PROD deployment:** keep `deploy-prod.yml` behind the protected `prod` environment (create it: it does not exist yet). Require explicit owner approval.
6. **ECS rollback:** the rollback job restores the previous ECS task-definition revisions recorded in the release manifest, then verifies them. **Artifact recovery:** name the plan artifact without `run_attempt`, or resolve it from the latest attempt.
7. **Flyway:** an explicit, approved one-off migration task step before Reports deploys. Take an RDS snapshot first.
8. **Validators:** move the route shapes and the service bindings into one data file read by Terraform tests, the plan checker and the runtime verifier.

**Acceptance:** `test-hm37-delivery.py` plus new tests for each rule. A CI-only change exercised end to end runs the four categories with no rebuild and no apply.

### 4.2 Functional QA diagnosis (read first, then fix)

| Item | Owner report or known state |
|---|---|
| Groq image analysis | Unavailable |
| Search and filters | Unavailable |
| Analytics dashboard | Integration not working |
| API Gateway routing | Only `/api/reports*` and `/api/geocoding/*` reach ECS Reports |
| Pipeline: Kafka consumers, Reports outbox, Elasticsearch, n8n | Outbox disabled (`N8N_ENABLED=false`) until explicit approval |

Start with logs and route inspection for each item, then fix the smallest cause. The Groq key is in SSM; it must never be printed.

### 4.3 Multiplatform acceptance

Run the same functional checklist on the web app, the APK and the EXE, against the same QA backend: login, list, detail, create with a photo, search, analytics, and map/geocoding. Record pass or fail per platform with screenshots. Launch alone is not acceptance.

### 4.4 Incremental PROD delivery (after 4.1)

| Step | Range | Size | Evidence |
|---|---|---|---|
| 1 | #146 (`ea61289..df6182f`) | 202 files / +24k | Validated (run 46753490238). Becomes mergeable after 4.1.4. |
| 2.. | `df6182f..a864fc7` | 670 files / +69k | **Split** at `dev` merge commits: ECS and Terraform platform (HM-27..37); Search (HM-39); Analytics (HM-40); n8n (HM-43); frontends and native apps (HM-49..51). Each slice must be validated as its own exact release through the new release-branch flow. |
| last | `a864fc7..a3c8457` | 12 files / +588 | HM-38 CD hardening. Already validated as the current QA release. |

**Each PR:**
- HM issues, commits and QA PRs;
- files and lines;
- links to the four categories on that exact SHA;
- acceptance criteria;
- reviewer JuanGuevara90.

**PROD blockers:** the ECS rollback (4.1.6), the Flyway step (4.1.7), the 2 gitleaks findings and the protected `prod` environment.
