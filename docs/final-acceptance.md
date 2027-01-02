# Final acceptance: two cycles, the rollback and the open issues

Prepared offline on 2026-12-31, after [session 2B](qa-migration-session-2.md#result-of-session-2b). **Session 3 is done: two consecutive valid cycles on 2027-01-01**: see [the attempts](#attempts-of-2027-01-01). Each session in AWS, each promotion to `qa` and each deployment needs
the authorization of the owner. PROD and the previous account are not part of it.

## What changed since 2B

| Finding of 2B | Correction | Expected effect |
|---|---|---|
| About 740 requests to S3 and ECS, one after another | At most six at a time (#275) | Backup, its verifications and the one at the start of `up` |
| Target groups of Reports, Search, Analytics, Map and Identity drained for 300 s, the default of AWS | 30 s in QA, and still 300 s in PROD | Stop from 8.4 to about 4 minutes |
| `up` took 45.3 minutes, and the criterion is 45 | It verified 151 files one by one (about 3 minutes) and copied two new images (about 2) | 40 to 42, with the images already in the registry |
| 21 of 2806 requests of the load gate failed | 20 were the DNS of the GitHub runner. The address is now resolved before measuring. The limits do not change | DNS failures no longer count as errors of QA |
| The Analytics check failed with a count hidden by privacy | The check accepts a hidden count only when the rule of five explains it | |

**These times are estimates.** `down` took 73.3 minutes, and 30 to 35 are expected. Only a real run proves the criterion, and no check is skipped to reach it.

## Session 3: the two cycles

With the sealed release `qa-1fce6b815c33-53060814051-1`, whose images are all in the registry. A cycle is `up`, its checks, and `down`.

| Step | Minutes | Accumulated |
|---|---:|---:|
| `session`, credentials and freeze verified | 5 | 5 |
| `up` of cycle 1 | 42 | 47 |
| `capture`, comparison, HTTPS, digests, and the smoke subset (Functional, Load baseline, one E2E) | 15 | 62 |
| `down` of cycle 1 | 35 | 97 |

**Both cycles in one lab session, one right after the other.** The tool asks for a quarter more than the slowest of the last three runs, 112 minutes on 2027-01-01 for `up` and a safe teardown. A cycle takes about 65 minutes with its checks. If the guard refuses the second one, it goes to the next session. Nothing may change between both.

### Attempts of 2027-01-01

First:

| Operation | Minutes | Limit | Steps |
|---|---:|---:|---|
| `up` | **54.4** | 45 | persistent 1.5, backup verified 4.6, foundation 12.9, databases 2.7, data host 12.8, DNS 1.3, identity 4.0, services 4.6, start 7.7 |
| `down` | 30.1 | 35 | stop 4.0, backup 13.6, destroy 10.4 |

No data was lost: 208 tables and 6,248 rows, 0 mismatches, and the captures are identical in what must stay. AWS was slower than in 2B, and the steps waited for each other without a need. The correction overlaps them ([how `up` works](ephemeral-qa.md#up)).

Second, with that correction:

| Operation | Minutes | Limit | Steps |
|---|---:|---:|---|
| `up` | 38.4 | 45 | persistent 0.6, foundation 12.2, databases 3.6, DNS 0.9, identity 3.9, data host 0.3, services 4.6, start 7.0 |
| `down` | **36.6** | 35 | stop 3.6, backup 16.2, destroy 15.1 |

No data was lost: 208 tables and 6,290 rows, 0 mismatches. A start before it was refused by the tool, with nothing created: the new verification did not understand a bucket without versioning.

The work of AWS took the same time in both teardowns (the database, 1.9 minutes). The steps with many requests from the computer were up to 1.8 times slower: each run of the AWS client takes 3.5 seconds, 2.1 of them only to start. The correction makes fewer runs: every verification of the teardown downloads the whole backup and calculates the SHA-256 of each file, in 30 seconds, and the logs are read six groups at a time.

Third, with both corrections (`3488c73`): **valid**. `up` 31.3 minutes, `down` 20.0, 208 tables and 6,555 rows, 0 mismatches.

Fourth, the consecutive one, with the same commit: **failed after 14 minutes**. dynv6, the external DNS, did not answer in 30 seconds when `up` published the name. It answered again a minute later. No service had started, and the environment was destroyed with the verified backup of the third. Now `up` tries the publication four times, 15 seconds apart; an answer that refuses the change still stops it at once.

Fifth and sixth, with `91fe915` in both and nothing changed between them: **two consecutive valid cycles**.

| | Limit | Fifth | Sixth |
|---|---:|---:|---:|
| `up`, minutes | 45 | 43.0 | 35.4 |
| Verified backup and `down`, minutes | 35 | 26.0 | 19.3 |
| Tables compared, with 0 mismatches | | 208 | 208 |
| Smoke load, p95 in ms | 1,000 | 599 | 671 |
| Backup | | `20270101T230803Z` | `20270102T001759Z` |

Each command ran once, and the DNS publication worked at its first attempt. RDS alone took 15.8 minutes in the fifth. The [record in #195](https://github.com/MathiasFer/HuellaMap/issues/195) has every step and the known failures of the gateway collection.

### Prerequisites

- [ ] Written authorization of the owner for account 190932707962, and the balance and time that the lab page shows. At least 3 h 50 min.
- [ ] The freeze is on, the worktree is clean at the approved commit, the same for both cycles and for session 4, and Docker works with 4 GB of memory and 15 GB of disk free.
- [ ] The candidate is the sealed one: SHA-256 of `candidate.json` starts with `52127A76`.
- [ ] The backups `20270101T202627Z` and `supabase-20270101T015211Z` are verified.
- [ ] The owner is available as `ADMIN` for 10 minutes after each `up`. Nobody else has that password.

### Commands

One PowerShell window. Load the passphrase, the profile and the E2E accounts as in [session 1](qa-migration-session-1.md#2-passphrase-and-credentials-never-on-the-screen): `USER_A`, `USER_B` and `ORG`.

```powershell
$repo      = '<worktree of origin/dev>'
$output    = 'C:\Projects\HuellaMap-qa-190932707962'
$candidate = 'C:\Backups\HuellaMap\qa\candidate-57b45c0-run-53055824085-1'
$account   = '190932707962'; $qa = @('--environment', 'qa', '--account', $account)
$env:AWS_PROFILE = 'huellamap-qa-v2'; $env:AWS_REGION = 'us-east-1'; $env:PYTHONUTF8 = '1'
Set-Location $repo

# Without AWS
git status --short; git fetch origin; git diff --stat origin/dev           # both empty
python scripts\qa-deployment-freeze.py status                              # FROZEN
python scripts\candidate-evidence.py verify-archives $candidate
(Get-FileHash "$candidate\candidate.json").Hash
python scripts\clean_account.py verify --input "$output\backups\20270101T202612Z"

# With AWS
aws sts get-caller-identity --query Account --output text                 # 190932707962
python scripts\clean_account.py session @qa --remaining 03:55              # the time of the lab page
```

Each cycle, with `$n = 5` and then `$n = 6`:

```powershell
$balance = Read-Host 'USD left, from the lab page'
python scripts\clean_account.py up @qa --yes --release $candidate 2>&1 | Tee-Object "$output\logs\cycle-$n-up.log"
python scripts\validate_reconstruction.py capture --account $account --label "cycle-$n-up" --output "$output\captures" --balance $balance

# Comparison with the last capture before a teardown. The attempts of 2027-01-01 keep their labels, so the next cycles are 5 and 6
$before = @{5 = 'cycle-3-before-down'; 6 = 'cycle-5-before-down'}[$n]
python scripts\validate_reconstruction.py compare "$output\captures\capture-$before.json" "$output\captures\capture-cycle-$n-up.json"

# Smoke subset, one after another: the sign-in tests share a local port. The reports test needs these variables, or it asks a local stack
$url = 'https://qa.huellamap.dynv6.net'; $env:E2E_API_BASE_URL = $url; $env:IDENTITY_ISSUER = "$url/auth/realms/huellamap"
$env:IDENTITY_CLIENT_ID = 'huellamap-web'; $env:IDENTITY_REDIRECT_URI = 'http://localhost:5173/oidc/callback'; $env:IDENTITY_FORWARD_HEADERS = 'false'
curl.exe --fail --silent --show-error --max-time 15 https://qa.huellamap.dynv6.net/health
python tests\e2e\test_reports_api_e2e.py
docker run --rm -e BASE_URL=https://qa.huellamap.dynv6.net -v "${repo}:/workspace:ro" -v "${output}\logs:/evidence" -w /workspace grafana/k6:0.54.0 run --summary-export=/evidence/cycle-$n-k6.json tests/load/reports-api.js
python tests\e2e\test_qa_browser_smoke.py https://qa.huellamap.dynv6.net
python tests\api-smoke\run-gateway.py --qa                                # six requests of Enrichment and Deduplication fail until the web of session 4

python scripts\validate_reconstruction.py capture --account $account --label "cycle-$n-before-down" --output "$output\captures" --balance $balance
python scripts\clean_account.py down @qa --yes --output "$output\backups" 2>&1 | Tee-Object "$output\logs\cycle-$n-down.log"
python scripts\validate_reconstruction.py capture --account $account --label "cycle-$n-down" --output "$output\captures" --balance $balance
python scripts\clean_account.py session @qa                                # then the second cycle, if its guard allows it, or End Lab
```

`--yes` applies the plans without a question, and the tool still refuses to delete a protected resource. In the time of each `up`:

- The telemetry monitor and its stored state (#208), in a Session Manager session of the data host: `sudo docker exec huellamap-mqtt-monitor cat /tmp/run`. It must show the last run of 2B.
- The owner opens Administration: the external posts, the assessments and the state of the collection are the same as before. **No collection is started.**

At the end: `python scripts\validate_reconstruction.py summary "$output\captures"`, and `supabase-backup.py` if Supabase changed.

### Acceptance criteria

| Criterion | Accepted when |
|---|---|
| Time | The tool prints 45:00 or less for `up`, and 35:00 or less for `down`, in both cycles |
| Data | `0 mismatches` in both, without an exception |
| Stable capture | Every line says PASS, with every load balancer target healthy |
| Images | The digests of the sealed release, and no other |
| Access | Certificate valid and HTTPS answers 200 |
| Smoke subset | The commands end with code 0, and the load gives p95 below 1,000 ms with less than 1 % of errors |
| Consecutive | No change of image, event, secret or configuration between them. A failure, a retry, an exception or an unfinished check means that the cycle does not count |

This guide said 500 ms until 2027-01-01, by mistake. #195 asks for the load baseline, and `tests/load/reports-api.js` has used 1,000 ms since 2026-12-01. The owner confirmed 1,000 ms before the valid cycles ran. The p95 of 500 ms with 50 users is a separate requirement of #214 and does not change.

### Evidence

The logs `cycle-*`, the captures, the summary, the `k6` file, the identifiers of both backups, and the balance before and after. They stay outside Git. A table with the results goes to this document and to #195, without names or tokens.

## Session 4: second release and real rollback

### Prerequisites

- [ ] Session 3 finished, QA destroyed and its backup verified.
- [ ] Before the session and without AWS: `dev` has the last commit of `qa`, the promotion to `qa` is merged with its four gates, and its candidate is downloaded and verified.
- [ ] The new candidate has **no new Flyway migration**: `git diff --name-only 1fce6b8 origin/qa -- '*db/migration*'` prints nothing. On 2026-12-31 it printed nothing.
- [ ] At the start of the session, the output of `python scripts\clean_account.py inputs @qa` is identical to the exported `github\qa-clean-tfvars.json`. If it differs, stop: the rollback would be refused.
- [ ] Separate authorizations of the owner: AWS, the renewal of the temporary credentials in GitHub, the deployment, the freeze off and on, the Rollback workflow, and the rollback of the Reports image for these two runs.
- [ ] The owner can approve the environment `qa-terraform-apply`, three times.

| Step | Minutes |
|---|---:|
| `up` with the sealed release | 42 |
| Credentials in GitHub, freeze off, stage (it copies the new images), protected Terraform release, Deploy QA, load and E2E, seal | 55 |
| Rollback to `qa-1fce6b815c33-53060814051-1`, with the digests and a smoke test | 20 |
| Return to the new release, and a stable capture | 20 |
| Freeze, backup and `down` | 40 |
| **Total** | **177** |

### Commands

The same window and variables of session 3, with `$repo` at `origin/qa`, and `up` with the **sealed** candidate. Then renew the credentials of GitHub with the two commands of
[session 2B](qa-migration-session-2.md): `refresh-aws-credentials.ps1 -Scope both`, and the three `QA_TF_APPLY_*`.

```powershell
python scripts\clean_account.py ready @qa --minutes 30
python scripts\qa-deployment-freeze.py off --apply                         # Rollback stays disabled
gh workflow run deploy-qa.yml --ref qa -f stage_only=true; Start-Sleep 15
$stage = gh run list --workflow deploy-qa.yml --limit 1 --json databaseId --jq '.[0].databaseId'
gh run watch $stage --exit-status
gh run download $stage --name release-manifest-1 --dir "$output\github\stage-$stage"
$sha = (Get-FileHash "$output\github\stage-$stage\release.json").Hash.ToLower()
gh workflow run qa-ecs-terraform-release.yml --ref qa -f operation=release -f manifest_sha256=$sha -f qa_run_id=$stage -f qa_attempt=1
# The owner reads the plan and approves it: only images of the services that changed
gh workflow run deploy-qa.yml --ref qa -f stage_only=false                 # load, E2E and seal
```

Write down `active` and `previous`. `previous` must be the release of 2B. Then the rollback:

```powershell
aws ssm get-parameters --names /huellamap/qa/app/releases/active /huellamap/qa/app/releases/previous --query 'Parameters[].[Name,Value]' --output text
$approval = 'Owner approval in #195, real rollback test'
gh workflow enable rollback.yml
gh workflow run rollback.yml --ref qa -f environment=qa -f allow_reports_schema_rollback=true -f recovery_approval="$approval"
# The owner approves the plan. After it: digests, the health page, and the smoke subset of session 3
python scripts\validate_reconstruction.py capture --account $account --label rollback --output "$output\captures" --balance $balance

# Return. The pointers were exchanged, so the same command goes back to the new release
gh workflow run rollback.yml --ref qa -f environment=qa -f allow_reports_schema_rollback=true -f recovery_approval="$approval"
python scripts\validate_reconstruction.py capture --account $account --label returned --output "$output\captures" --balance $balance

gh workflow disable rollback.yml
python scripts\qa-deployment-freeze.py on --apply
```

Finish with the backup and `down` of session 3. **They start with 85 minutes left, whatever is pending.** The release workflows refuse to begin unless 30 minutes are left besides the teardown.

### Why the rollback is compatible

The workflow compares the SHA-256 of the Terraform inputs with the one stored in the seal. The inputs exported in 2B still give the sealed value, and they name only persistent resources, so a teardown does not change them.

1. **`observability` stays off until the rollback is finished.** It is part of those inputs, so turning it on makes every earlier seal incompatible. The same is true for the events, the integration services and their limits.
2. The rollback accepts only the active release or the previous one. Do not seal a third release before it.
3. The image of Reports changes, so the workflow asks for `allow_reports_schema_rollback` and `recovery_approval`, in both directions. The schema does not change.
4. Identity, Search, Analytics, Map, Organization and Enrichment change too. Scraper, Deduplication and the web may keep their images.

### Acceptance criteria

| Criterion | Accepted when |
|---|---|
| Seal | Deploy QA ends with the load and the E2E passed, and `validated: true` in the new manifest |
| Unchanged services | Same digest in both manifests |
| Rollback | `active` is `qa-1fce6b815c33-53060814051-1`, every running task has its digests, and 15 minutes or less **from the start of the workflow**. The time of the approval is part of it, so the owner waits for it |
| Return | `active` is the new release, and the capture has no failed line |
| Data | No difference in the reports, the photos and the accounts before and after |
| End | Rollback disabled, freeze on, verified backup, and QA destroyed |

**Evidence:** the links of the runs, both manifests, the pointers in the four moments, the captures `rollback` and `returned`, and the start and end of each run.

If a step fails after the freeze was turned off: freeze on, and `down`. The sealed release of 2B and the backups remain. A failed rollback is reported as failed, never repeated until it passes without writing it down.

## After the rollback: Prometheus and Grafana

Only when session 4 recorded the rollback and the return. **From this moment the earlier seals are not valid for a rollback**, and the next release must be sealed again.

The code is ready and was tested without AWS. [Its guide](../infrastructure/observability/README.md#optional-ephemeral-qa) explains what it creates.

1. Owner approval for the two generated secrets, the network rules, the restart of the five Java services, and the containers in the data host.
2. With at least 85 minutes for the teardown and 40 more. In the worktree, add `"observability": true` to `qa` in `infrastructure/terraform/environments/clean.json`, without a commit yet.
3. `python scripts\clean_account.py up @qa`, without `--yes`. The plan may only add rules, one document and new versions of task definitions.
4. `python scripts\qa-observability.py install --account $account`. It must print `TARGETS 15 of 15`, `GRAFANA anonymous request 401` and 1024 MB or more available.
5. Open Grafana through Session Manager, on `http://127.0.0.1:13000`. There is no public address. The three dashboards show data.
6. If all of it passed, a pull request keeps the setting, and the variables `QA_CLEAN_TFVARS_JSON` of GitHub are exported again. Otherwise run `remove` and discard the setting.

## Outstanding evidence matrix

This matrix tracks the gaps recorded at the pinned review baseline. Evidence from subsequent sessions can satisfy an item when its candidate, run and result are linked. Local tests, recorded AWS executions, technical review and human approval are separate evidence types.

| Issue | Evidence already available | Missing evidence for closure |
|---|---|---|
| [#51 HM-37](https://github.com/MathiasFer/HuellaMap/issues/51), [#196 HM-58](https://github.com/MathiasFer/HuellaMap/issues/196) | Selective reuse in CI and protected QA delivery with a seal | Two consecutive Reports-only deliveries with unchanged digests and verified manifests, plus qualifying rollback evidence. See the [minimal execution plan](reports-selective-deployment-evidence.md). |
| [#195 HM-57](https://github.com/MathiasFer/HuellaMap/issues/195) | [Two consecutive valid cycles](#attempts-of-2027-01-01) on 2027-01-01 | Real rollback between compatible seals and independent review of the evidence. |
| [#194 HM-56](https://github.com/MathiasFer/HuellaMap/issues/194), [#201 HM-63](https://github.com/MathiasFer/HuellaMap/issues/201) | Repository safeguards for private access | Authorized dedicated instance profile, bastion access after successive reconstructions and audit evidence. The negative isolation tests can run separately. |
| [#202 HM-64](https://github.com/MathiasFer/HuellaMap/issues/202), [#215 HM-77](https://github.com/MathiasFer/HuellaMap/issues/215) | Nine services and 37 routes exercised locally via [Newman](../tests/api-smoke/README.md#recorded-local-evidence) | Link the successful CI execution with the corresponding coverage. |
| [#203 HM-65](https://github.com/MathiasFer/HuellaMap/issues/203), [#212 HM-74](https://github.com/MathiasFer/HuellaMap/issues/212) | Local business flows. In QA after each reconstruction, the direct flow from Reports to Search, Analytics and web: 13 of 13 | The external and the organization flows in QA. |
| [#205 HM-67](https://github.com/MathiasFer/HuellaMap/issues/205) | Runbooks and static technical observations in the [review register](runbook-reviews.md) | Independent reviewer for the two runbooks and owner sign-off. Link supporting ATAM/QuaDAI evidence. |
| [#206 HM-68](https://github.com/MathiasFer/HuellaMap/issues/206) | Nine-service deployment in session 2B | 429, 401 and 403 shown in QA after a reconstruction. Pending: the six corrected routes in QA, after session 4. Full external-source acceptance depends on an authorized source. |
| [#208 HM-70](https://github.com/MathiasFer/HuellaMap/issues/208) | MQTT telemetry observed in QA. After a rebuild the broker starts, refuses clients without an account or TLS, and the monitor keeps its last state | Alert delivery in QA, and telemetry of a complete real collection. |
| [#211 HM-73](https://github.com/MathiasFer/HuellaMap/issues/211) | Ten Organization checks in session 2B, final sign-in failed | Successful Organization web flow with cleanup in QA and Map validation on Android and Windows. |
| [#214 HM-76](https://github.com/MathiasFer/HuellaMap/issues/214) | Local load and recovery baseline, smoke results after each restore, and [two load profiles](hm-76-load-profiles.md) | Owner decision about the capacity profile, and publication in QA while a consumer is stopped. |
| [#213 HM-75](https://github.com/MathiasFer/HuellaMap/issues/213), [#216 HM-78](https://github.com/MathiasFer/HuellaMap/issues/216) | Architecture, decision records and staged acceptance | Link final evidence and record scope decisions for tenth service, monitoring, AD, HA and bastion. Complete independent documentation review. |
| [#72 HM-47](https://github.com/MathiasFer/HuellaMap/issues/72) | Automation implementation | Controlled 100-report run, flag off/on checks and alerts. |
| [#224](https://github.com/MathiasFer/HuellaMap/issues/224) | Operational QA domain used in the recorded runs | Written authorization and university DNS change. |
| [#239 HM-79](https://github.com/MathiasFer/HuellaMap/issues/239) | Live QA validation for USER and ORGANIZATION on 2027-01-01 | Live QA validation for ADMIN. |
| [#240 HM-80](https://github.com/MathiasFer/HuellaMap/issues/240) | Local historical posts exercised with sealed artifacts | Approved photo rules and independently labelled evaluation. Live external moderation and source evidence remain pending. Keep automatic publication off. |

### Completed evidence retained

- #204 HM-66: [local load baseline](hm-58-local-integration-scenarios.md#local-load-baseline-hm-66) with 50 users for two minutes, plus the CI load gate.
- #200 HM-62: [recorded Swagger examples](hm-62-api-reference.md#recorded-examples) for the nine services.
- #207 HM-69: [10-minute Kafka outage exercise](hm-42-event-recovery.md#outage-exercise-of-2026-12-31-hm-69) with 50 changes and two publishers.

## Order

1. Promotion to `qa` and its four gates, without a deployment.
2. Session 3, with the two cycles. **Done on 2027-01-01.**
3. Session 4, with the rollback. The QA checks of the table run in both sessions, in the time that is left.
4. Metrics, independent review, #216 and #213.

Preserve at every step the sealed release, the backups `20270101T004901Z`, `20270101T151239Z`, `20270101T182210Z`, `20270101T202627Z`, `20270101T230803Z`, `20270102T001759Z` and `supabase-20270101T015211Z`, and the earlier ones.
