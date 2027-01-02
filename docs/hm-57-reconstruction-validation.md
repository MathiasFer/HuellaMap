# HM-57: two reconstruction cycles in AWS

This report preserves the December 24 executions and their historical thresholds. For the nine-service run and its measured outcome, see [session 2B](qa-migration-session-2.md#result-of-session-2b). Use the [current acceptance procedure](final-acceptance.md) for a new session. Neither report changes the [approved criteria](hm-57-acceptance-criteria.md).

Execution checklist. **Session A ran on 2026-12-24** ([results](#results-of-session-a)), and so did session B ([results](#results-of-session-b)). Every phase needs its own authorization of the owner. PROD, the workflows, the
gates and the approvals do not change. [ephemeral-qa.md](ephemeral-qa.md) explains the commands.

Two cycles of teardown and reconstruction with the sealed release `qa-b6d3662564fd-49600693576-1`, in two Academy sessions. QA ends
destroyed after each session.

```
A: separation -> down 1 -> up 1 -> verification -> down 2
B: up 2 -> verification -> locks and rollback refusal -> down 3 -> up 3 -> verification -> down 4
```

## Results of session A

Local time (UTC-5) of 2026-12-24. QA ended destroyed, not stopped. PROD was not touched and the deployment freeze stayed active.

| Operation | Minutes | Target of 30 | Detail |
|---|---|---|---|
| `down` 1 | 30.4 | **NOT met**, by 0.4 | Stop 0.9, backup 17.5, destroy 10.4. RDS was stopped, and starting it is part of the backup time |
| `up` 1 | **42** (13:01 to 13:43) | **NOT met** | 24.4 of a first attempt that failed, 17.3 of the one that continued it, and the pause between them |
| `down` 2 | 17.2 | Met | Stop 1.3, backup 7.3, destroy 6.7 |

The progress file, and so `T summary`, shows 17.3 for `up` 1, because the tool then only measured the last process. **42 is the real value.**

**Why `up` 1 failed.** In the identity step Terraform reported "Provider produced inconsistent final plan". The realm task copied the
containers of the Identity task as AWS returned them, and AWS had added fields. The restored rows had already been compared, so no data was
affected. The definition of the containers is now shared inside the code, also for the database backup task, which had the same pattern. The
error was reproduced with the real provider and an AWS simulator, and disappears with the fix. **It is not confirmed in AWS until `up` 2.**

**The failure is not the only cause of the missed target.** Without it, `up` 1 would have taken about 37 minutes: 23.8 until the identity
step in the first attempt, and 13.2 from there in the second. Restoring RDS from its snapshot takes 11.8 of them. `up` 2 can miss the 30
minutes too.

| Stage of `up` 1 | Minutes | Slowest part |
|---|---|---|
| Preparation and persistent | 1.5 | |
| Foundation | 12.5 | RDS from its snapshot, 11.8 |
| Databases, with the comparison of rows | 2.8 | |
| Data host | 5.2 | |
| DNS | 1.4 | |
| Identity (second attempt) | 1.5 | |
| Services (second attempt) | 4.3 | Two load balancers and the VPC link, 2.1 to 2.7 each |
| Start (second attempt) | 7.4 | The Reports service, 3.6 |

The most realistic saving, **not implemented or measured**, is to create the load balancers and the VPC link of the services while RDS is
restored: they hold no data and write nothing, and it could save about 3 minutes. The data host cannot start earlier, because n8n uses the
restored database. These changes alone would leave `up` above 30 minutes, so `up` 2 is measured by stage before deciding anything. The
criterion of 30 minutes does not change.

| Check | Result |
|---|---|
| Separation of the state | The 32 persistent resources did not change |
| Rows restored in AWS by `up` 1 | 180 tables, 4951 rows, 0 mismatches, compared before any service started |
| Backup of `down` 2, restored locally | 5035 rows, 0 mismatches; 64 photos and 30 parameters |
| Release | `qa-b6d3662564fd-49600693576-1`; the five services stable with the sealed digests, no image built |
| Load balancers | 3, with 8 healthy targets |
| Kafka, Elasticsearch, n8n | 12 checks passed |
| DNS, HTTPS, certificate | Passed: TLS 1.3, 187 days left. Only for `qa.huellamap.dynv6.net` |
| Report with a photograph | Created, read again identical, found once in Search. Its survival is checked after `up` 2 |
| API and browser E2E | Passed |
| Load, 20 users for 60 seconds | 3255 requests, 0 errors, p95 657 ms |
| Comparisons `start`/`down-2`, `down-1`/`up-1`, `up-1`/`down-2` | GO |
| Integration E2E of Analytics | **Not run**: the dedicated account has no ORGANIZATION role |

The first capture after `up` 1 said NO-GO for two reasons: an old Analytics task was still leaving its load balancer, and the comparison
did not expect `data/host-ready` to appear for the first time. The capture was repeated with QA stable, and the comparison was corrected
for that parameter only. The GO results above use the corrected comparison.

**Limitations**

- Cycle 1 missed the time target in both operations. Issue #195 then asks to document the cause and the fix, **and to repeat the cycle**.
  Session B as planned gives one cycle inside the target at most (`down` 2 and `up` 2). A second consecutive one needs `down` 3 and `up` 3,
  or a decision of the owner.
- The password of the restored Keycloak administrator is unknown: the value in the parameters does not open it, probably because the database
  came from the previous one. No existing user or password was changed.
- Bastion access, the university name and a real rollback were not validated.

**What remained.** No load balancer, RDS instance, EC2 host, ECS cluster, NAT gateway, elastic IP, API Gateway or VPC endpoint. The network,
the data volume (50 GiB), 3 EBS and 5 RDS snapshots, 6 repositories, the certificate and 3 buckets stay.

**Costs, all estimated.** Between 1.1 and 1.8 USD for the session, from the time used and the plan. About 0.30 USD per day with QA down. The
balance was 7.00 USD before the session; the one after it has not been read, so there is no measured cost yet.

## Results of session B

Local time (UTC-5) of 2026-12-24. Two more cycles ran in one laboratory session. QA ended destroyed. PROD was not touched and the
deployment freeze stayed active.

| Operation | Minutes | Target of 30 | Detail |
|---|---|---|---|
| `up` 2 | **52.8**, with 11 of waiting for a decision | **NOT met** | Stopped by the [incident](#incident-a-service-that-was-still-writing) below. About 39 without it |
| `down` 3 | 31.5 | **NOT met**, by 1.5 | Stop 7.4, backup 13.2, destroy 9.1 |
| `up` 3 | **40.0** | **NOT met** | One run, without failures or exceptions |
| `down` 4 | 29.2 | Met | Stop 7.4, backup 10.4, destroy 9.4. Backup with 5626 rows, 0 mismatches |

| Check | `up` 2 | `up` 3 |
|---|---|---|
| Restored rows against the backup | 179 of 180 tables identical, one accepted once | 180 tables, 5414 rows, 0 mismatches |
| Report and photograph of session A | Identical, found once in Search | Identical, found once in Search |
| Services with the sealed digests, Kafka, Elasticsearch, n8n, secrets, certificate, DNS, HTTPS | Passed | Passed |
| Load balancers | Passed in the second capture | An old Analytics task was still draining. Not repeated, to start `down` 4 |
| API and browser E2E | Passed | Passed |
| Integration E2E with Analytics | Passed, after correcting the test | Passed |
| Load, 20 users for 60 seconds | 3244 requests, 0 errors, p95 690 ms | 3188 requests, 0 errors, p95 617 ms |

- **The realm correction of session A is confirmed in AWS:** the identity step finished in both reconstructions.
- **ORGANIZATION role.** `e2e-role` assigned it to `hm57-e2e-org-9d7cfd` only. The task compared 106 other users, credentials, roles and
  clients: 0 changes. The temporary administrator was deleted and could not sign in. The role survived `down` 3 and `up` 3.
- **Lock and time guard.** During `down` 3, `ready` and `up` were refused. `ready --minutes 230` was refused for lack of time.
- **The integration E2E was out of date.** The dashboard asks an organization to confirm its access on the first visit. The test waited for
  the figures without pressing that button. It now presses it, and no check was removed.

### Incident: a service that was still writing

`up` 2 stopped before starting any service, because one table of 180 differed from the backup of `down` 2: `keycloak.jgroups_ping`, where
Keycloak writes every minute that it is alive. Its single row had `last_update` 18:58:06 UTC in the snapshot and 18:59:06 in the dump.

- **Cause.** `down` asked ECS for the tasks that should be running. A task that is shutting down is no longer one of them, but its
  containers work until its load balancer drains. In `down` 3 the tasks of Identity, Reports, Search and Analytics were still alive about 5
  minutes after the order to stop. The snapshot and the dumps were made in that interval, so any of them could have written between both.
- **Effect.** No data was lost: the other 179 tables were identical. A report created in those minutes could have been in only one of the copies.
- **One-time exception.** The owner authorized accepting this row for `up` 2 only. It was done outside the repository, limited to the backup
  `20261224T185801Z`, its manifest, and the exact content of both rows; the 180 tables were compared again. The tool then printed "0
  mismatches": **the correct reading is 179 identical tables and one accepted difference.** The rule of the repository never changed.
- **Correction.** Before copying anything, `down` waits until every task is STOPPED, and the backup task refuses any other session in the
  databases, before and after reading them. The snapshots are created after that. A simulated teardown with tasks that are still stopping
  fails with the previous code; another test uses a real PostgreSQL with an open session.
- **Confirmation.** The backup of `down` 3 has no row in that table, as after a clean stop, and `up` 3 found 0 differences without exceptions.

The wait makes `down` about 6 minutes longer. Safety has priority over the target.

### Duration of every stage

| Stage | `up` 1 | `up` 2 | `up` 3 |
|---|---|---|---|
| Preparation and persistent | 1.5 | 1.4 | 1.2 |
| Foundation | 12.5 | 13.3 | 11.5 |
| of it, RDS from its snapshot | 11.8 | 12.5 | 10.6 |
| Databases, with the comparison of rows | 2.8 | 2.8 | 3.2 |
| Data host | 5.2 | 5.9 | 6.6 |
| DNS | 1.4 | 1.4 | 1.5 |
| Identity | 1.5 | 3.6 | 3.4 |
| Services | 4.3 | 4.5 | 5.2 |
| Start | 7.4 | 6.5 | 7.1 |
| **Total without interruptions** | **about 37** | **about 39** | **40** |

Three measurements agree: **`up` needs 37 to 40 minutes, so 30 is not reachable with the present sequence.** Possible savings, none of
them implemented or measured:

| Change | Possible saving | Risk |
|---|---|---|
| Create the load balancers and the VPC link of the services while RDS is restored | 3 to 4 minutes | Low: they hold no data |
| Start the data host while RDS is restored, with n8n stopped until the rows are compared | 4 to 6 minutes | Medium: changes the order that protects the data |
| Shorter draining of the load balancers in `down`, now 300 seconds | About 4 minutes of `down` | Low without traffic |

With the first two, `up` would take about 30 to 33 minutes. The criterion does not change here: that is a decision of the owner.

### What is still pending in issue #195

This is the list at the end of session B. The owner [revised the criteria](hm-57-acceptance-criteria.md) afterwards, without changing these results.

- Two consecutive cycles of 30 minutes or less.
- Bastion access, the university name, a real rollback, and an independent technical review of the evidence.
- An interrupted teardown in AWS (optional).

**Costs, all estimated.** Between 1.1 and 1.7 USD for the three hours of the session, and about 0.30 USD per day with QA down.
Each cycle adds one RDS and one EBS snapshot, which are never deleted automatically: now there are 6 and 5. The balance was 6.80 USD before the session; the one after it has not been read.

## Budget

`validate_reconstruction.py budget` calculates it with list prices and 25% of margin. They are estimates; the balance of the lab page
is the only real figure, and it can be hours late.

| Part | USD |
|---|---|
| Everything running, per hour | 0.45 |
| Session A (3 h 10 min) | 1.79 |
| Session B (2 h 25 min) | 1.37 |
| QA down, per day | 0.30 (to be measured) |
| QA as it is now, per day | 0.45 |
| Emergency reserve, never planned | 1.50 |

Both sessions, one day apart, need a balance of **4.96**. Add 0.45 for each day until session A. Session B alone needs **2.87**, plus
0.30 for each day down.

## Before starting the lab

- [ ] HM-57 merged, or its branch checked out. The code of `dev` before HM-57 leaves the old state path open.
- [ ] Offline rehearsal passed with the real state: `validate_reconstruction.py rehearse --backup <backup folder>`.
  Run one at a time: each one first deletes the decrypted files of any other.
  It says why each task definition changes, and that before the teardown RDS changes only its deletion protection and final snapshot.
- [ ] Deployment freeze authorized and applied: `qa-deployment-freeze.py status` says `FROZEN` and lists no unfinished run.
- [ ] Docker started. `gh auth status` works. The backup passphrase is at hand.
- [ ] In this terminal only: `QA_E2E_USER_A_*`, `QA_E2E_USER_B_*` and `QA_E2E_ORG_*` (`USERNAME` and `PASSWORD`). GitHub does not show them again.
- [ ] A folder outside the repository for captures and backups, with 5 GB free.
- [ ] Session B: merge the corrections of session A first. Without them `up` can stop in the identity step again.

`T` is `python scripts/validate_reconstruction.py` and `Q` is `python scripts/clean_account.py`. Each `Q` command also needs
`--environment qa --account 612504579039`, and each `T capture` needs `--account 612504579039 --output <captures>`.

## Session A

| Minute | Step | Command |
|---|---|---|
| 0 | Record the time of the lab page | `Q session --remaining HH:MM` |
| 1 | Balance | `T budget --session A --balance <USD>` |
| 2 | Inventory | `T capture --label start --balance <USD>`, `Q status` |
| **G1** | **Go** if the budget says GO, the account is right, the deployments are frozen, at least 3 h 20 min remain and no workflow is active | |
| 10 | Rehearsal on copies of the state | `Q split` |
| **G2** | **Go** if no persistent resource changes, and only the three load balancers and what depends on them are created again | |
| 18 | Separation | `Q split --apply` |
| 23 | Check it | `T capture --label separated`, `T compare <start> <separated>` |
| 25 | Input of the workflows, in `qa` and `qa-terraform-apply` | `Q inputs`, then `gh variable set QA_CLEAN_TFVARS_JSON --env <name>` |
| 30 | Teardown 1 | `Q down --output <backups>` |
| 70 | Check it | `T capture --label down-1`, `T compare <separated> <down-1>` |
| **G3** | **Go** if the input was set in both environments, the comparison says GO, "destroyed, not stopped" passed and at least 2 h remain | |
| 73 | Reconstruction 1 | `Q up` |
| 113 | Verification | [Below](#verification), with `T report create` |
| **G4** | At minute 145, or with 1 h 20 min left, start the teardown even if the verification is not finished | |
| 145 | Teardown 2 | `Q down --output <backups>` |
| 185 | Check it | `T capture --label down-2 --balance <USD>`, `T compare <up-1> <down-2>` |

## Session B

| Minute | Step | Command |
|---|---|---|
| 0 | Time and balance | `Q session --remaining HH:MM`, `T budget --session B --balance <USD>` |
| 2 | Nothing changed while it was down | `T capture --label start-b --balance <USD>`, `T compare <down-2> <start-b>` |
| **G5** | **Go** if both say GO and at least 2 h 40 min remain | |
| 10 | Reconstruction 2 | `Q up` |
| 50 | Verification | [Below](#verification), with `T report check` on the file of session A |
| 80 | Deployments are accepted only when they fit | `Q ready` accepts; `Q ready --minutes 230` refuses |
| 85 | Two operations at the same time | With `down` running, `Q ready` and `Q up` in another terminal must refuse |
| **G6** | With 1 h 20 min left, start the teardown | |
| 85 | Teardown 3 | `Q down --output <backups>` |
| 125 | Final state | `T capture --label down-3 --balance <USD>`, `T compare <up-2> <down-3>` |
| 130 | Report | `T summary <captures>` |
| Next day | Residual cost | Read the balance again, without starting anything |

## Verification

About 30 minutes. Both cycles run the same checks.

1. `T capture --label up-1` (or `up-2`) and `T compare` with the capture before the teardown. It checks:
   - the five services with the exact digests of the release, and every target of the three load balancers, including the storage broker;
   - Kafka, Elasticsearch, n8n and its proxy, with the checks of the data host itself;
   - DNS, HTTPS and the expiry of the certificate;
   - every persistent resource, photo and secret.
2. The photograph and the report:
   - Cycle 1: `T report create --file <captures>/report.json`. It never replaces an existing file.
   - Cycle 2: `T report check --file <captures>/report.json`. Every field of the report and every byte of the photograph must be the same.
     They crossed two backups, two teardowns and two databases.
   - Add `--search` if `Q status` shows `outbox` and `search_consumer` active.
3. `python tests/e2e/test_reports_api_e2e.py`, `python tests/e2e/test_qa_browser_smoke.py https://qa.huellamap.dynv6.net` and, with the
   events active, `python tests/e2e/test_qa_integration_e2e.py`. They need `E2E_API_BASE_URL` and `IDENTITY_ISSUER`, as in `deploy-qa.yml`.
4. The load baseline of `deploy-qa.yml`: `tests/load/reports-api.js` with `grafana/k6:0.54.0`.

These are a subset of the gates and do not replace them. No release is approved or sealed here.

`up` already compares every table of the five databases with the backup before any service can write. After that moment the databases
change legitimately (sessions, events), so the capture requires the result of that comparison instead of repeating it.

The captures take the release and its digests from the sealed manifest, not from the progress file. The workflows do not write that file,
so until the first `up` it names an older release. A running service, or the progress of a finished `up`, with another digest is a failure.

### Role of the organization account

The integration E2E needs the ORGANIZATION role in the dedicated account `hm57-e2e-org-9d7cfd`. After `up`:

```
python scripts/clean_account.py e2e-role --environment qa --account 612504579039
```

It runs the realm task with `infrastructure/realm/grant-e2e-organization.py` in its second container. The account and the role are fixed in
that file, and it refuses any environment but QA. It uses the temporary administrator that `up` also uses, always deletes it, and confirms
that it can no longer sign in. Users, credentials, roles and clients of both realms are compared before and after. If the task fails, the
normal realm task runs next, because it also deletes the temporary administrator. If that fails too, it says `CLEANUP NOT CONFIRMED`: repeat the
command. The role stays in the database, so the next backup keeps it.

### Secrets that change legitimately

| Parameter | Why | What is required |
|---|---|---|
| `data/host-ready` | Each data host writes its id | It is the current host |
| `reports-service/ecs/BROKER_CLIENT_P12`, `BROKER_STORE_PASSWORD` | Each storage broker issues a new client identity | It opens with its password, the same CA issued it, and it is valid |
| `kafka/<service>/certificate-pem`, `key-pem` | Only renewed close to their expiry | The same CA issued it, the key belongs to it, and it is valid |

Any other secret must be identical, including both CAs, the n8n key, the database passwords and the active release. A missing or unknown
secret is a failure. The administrator password of RDS is not in this list: AWS generates it for each instance, and only the bootstrap
uses it. The captures store keyed hashes, never values.

## Older workflows

The branch `qa` still has the workflows from before the separation. They know no lock. Two barriers stop them, and neither depends on
credentials. Both were tried offline with the real code of `qa` and a local AWS simulator.

| Older workflow | What it could do | What stops it |
|---|---|---|
| QA ECS Terraform release, and Rollback, which calls it | Plan and apply on `clean-platform/qa.tfstate`: a second network | The closed state path and the new input |
| Deploy QA | It runs no Terraform. It pushes approved images, checks the running services, and seals and activates a release | The new input, in its first job with AWS |

1. **Closed state path.** `split --apply` moves the disposable state to `clean-disposable/qa.tfstate` and leaves in the old path a file that
   Terraform refuses in `init`, `plan`, `apply`, `destroy` and `state`. `up` and `down` refuse to work if that path is open or if a real
   state appears in it.
2. **New input.** `inputs` prints `QA_CLEAN_TFVARS_JSON` in a format that the older code refuses, and the new code refuses the old one.
   It only works **after setting the variable in both environments**, so do it right after the separation. Until then Deploy QA is only
   stopped by its own check of the running services, which fails while QA is stopped.

Limit: Deploy QA can push approved images to the registry before it reads the input. That changes no service, state or release.

### Deployment freeze

The freeze comes first, and both barriers stay as additional protection. It disables only the workflows in GitHub that can deploy QA with
the older code. It changes GitHub settings, so `--apply` needs authorization of the owner.

| Workflow | Now (2026-12-22) | During the freeze | Afterwards |
|---|---|---|---|
| Deploy QA | Active | Disabled | Active |
| QA ECS Terraform release | Active | Disabled | Active |
| Rollback | Disabled | Disabled | Disabled, as before |

It does not touch the seven workflows of the pull request checks, PROD, environments, secrets or approvals. The "Terraform" workflow stays
active because it is one of those checks; started by hand, it can only plan.

```
python scripts/qa-deployment-freeze.py status
python scripts/qa-deployment-freeze.py on            # shows the changes
python scripts/qa-deployment-freeze.py on --apply    # needs authorization
```

- **Start:** before session A. It fails if GitHub does not confirm the change, or if a run is not finished: disabling does not stop it.
- **During:** nobody deploys QA from GitHub, and nobody runs an old one again. `split --apply` refuses to start without the freeze.
- **End:** `off --apply`, after `dev` is promoted to `qa` through its gates and the new input is in both environments. It refuses while the
  branch `qa` has the older code.
- **If the separation is not applied:** `off --apply --migration-cancelled`. Never use it after `split --apply`.

Do not renew the AWS credentials of GitHub during the freeze either.

After the promotion the workflows use the new path, the lock and `ready`.

## When to stop

| Situation | What to do |
|---|---|
| Wrong account, active workflow or a budget NO-GO | Start nothing |
| `split` shows a change in a persistent resource | Do not use `--apply`. Nothing changed. Continue offline |
| `split --apply` is interrupted | `unlock`, and repeat it. The copy `clean-platform/qa.before-split.tfstate` has the complete original |
| The backup, its copy in S3 or its local restore fails | Nothing is destroyed. Repeat `down` once; then `contain` |
| `down` is interrupted after it began to destroy | Repeat `down`. It uses the same verified backup |
| `T compare` says NO-GO after a teardown | Do not start `up`. Look at the resource first; the backup and both snapshots exist |
| The restored rows differ | No service starts. `down`, and then `up --restore <backup folder>` |
| `up` fails twice for the same reason | `down`, and fix it offline. Never investigate with QA running |
| 1 h 20 min left | `down`, whatever is pending |
| No time for `down` | `contain --delete-load-balancers`. It is not a teardown: the next session starts with `down` |
| The balance reaches 1.50 | Only `down` or `contain` |
| Credentials expire | Copy them again and repeat the same command |

The separation can only be undone before the first teardown: copy `clean-platform/qa.before-split.tfstate` over
`clean-platform/qa.tfstate` and follow [ephemeral-qa.md](ephemeral-qa.md#separate-the-states-of-the-current-qa-once). Afterwards, go forward.

## What this does not validate

These criteria of issue #195 stay **pending**. No other check counts as passing them.

- **Bastion access.** The clean stack has no bastion. The hosts use Session Manager, which is a different mechanism.
- **University name.** It depends on the DNS administrator of the university. Only `qa.huellamap.dynv6.net` is checked.
- **Real rollback.** It needs `dev` promoted to `qa` through its gates, two releases sealed after the separation, and another session. The
  refusal of an older release is tested offline in `tests/cicd/test-deployment-target.py`.
- **Interrupted teardown in AWS** (optional third cycle). It is only tested with the simulator.
