# Session 2 in account 190932707962: nine services, projections and first sealed release

**Prepared offline on 2026-12-30. Session 2A ran on 2026-12-31 ([result](#result-of-session-2a)); 2B ran the same day ([result](#result-of-session-2b)).** The context is in
[qa-account-migration.md](qa-account-migration.md). All commands are for one PowerShell window, which stays open.

The plan has two lab sessions, because one does not have the time (see [Time, cost and memory](#time-cost-and-memory)):

| Session | Goal | Ends with |
|---|---|---|
| **2A** | The nine-service candidate without the Scraper, projections, business checks of the interactive services | Verified backup, QA destroyed |
| **2B** | External posts from the Scraper to moderation, GitHub release, live gates and seal | First sealed release, verified backup, QA destroyed |

Automatic publication stays off: Terraform fixes it to `false`. n8n stays off. PROD and the previous account do not take part.

## What session 1 left

Session 1 is accepted as an account migration. **It is not one of the two HM-57 cycles**: its `up` was interrupted and its first `down` was refused.
Search and Analytics were not validated: they are empty until the backfill of this session.

| Finding | Cause | Correction |
|---|---|---|
| `compare` said NO-GO: a new bucket, `huellamap-backups-qa-190932707962` | The first `down` of an account creates the bucket of its backups, after the first capture | It is now a note, only for that exact name and only between a capture without a backup and one with it. Any other new bucket, a change or a loss is still NO-GO. The two real captures now say GO |
| `down` refused: "Shutdown is unconfirmed for 1 ECS tasks" | One hour after a task ends, ECS still listed it but no longer described it. The process had already seen it `STOPPED` | A task that this process saw `STOPPED` stays confirmed, unless ECS lists it as running again. One that it never saw `STOPPED` still blocks, also with the answer `MISSING`, and the message names it |

The refusal was correct with what the tool knew: nothing was destroyed, and the repetition worked. If it appears again, repeat `down`. Never skip it.

The capture now covers the nine services: their registries, their certificates and the exact number of ECS services: nine with the web in session 2A, without the
Scraper, and ten in session 2B.

## The held events of the demo seed

**Without this step the backfill would be incomplete.** The seed holds 140 events so that they never reach n8n. The approved release publishes the events of a report in order
([HM-42](hm-42-event-recovery.md)), so a held event blocks the snapshot of its report. Rehearsed with the real backup, without network:

| Case | Snapshots published |
|---|---:|
| Events as they are | 31 of 131 |
| After `park-seed-events.py --apply` | 131 of 131, and none of the 140 held events |

The step sets `parked_at` in those 140 rows, and nothing else. It is one transaction, it can be repeated, and it refuses any other set. They are not marked as published, because they
were not. Two effects: later changes of those 100 reports also reach the other services, and Reports logs `REPORTS_OUTBOX_BACKLOG_ALERT parked=140`, which is expected.
It changes QA data, so the owner approves it together with the session.

**Recovery and evidence.** The original rows are never deleted, and only `parked_at` changes. `--undo` clears it, and the 140 rows are again exactly as they were; a test compares them. Each run
writes two `EVIDENCE` lines with the counts and the SHA-256 of the other columns, before and after: the hash must be the same in all of them, and the SQL cancels itself if it is not. The lines have
no content of the events. `down` saves that log in the encrypted backup. The backup of session 1 also keeps the rows as they were. After `--undo` the rows block again the later events
of their reports, so turn the outbox off first.

## 1. Secrets, on the computer of the owner

Do this days before. `Save` and `Check` do not use the network. Values are hidden, never an argument, and stay encrypted for this Windows user in
`%USERPROFILE%\.huellamap-backup\integration`.

| Parameter under `/huellamap/qa/` | Needed in | Where to get it |
|---|---|---|
| `deduplication/url` | 2A | Supabase, Connect, **Transaction pooler** (port 6543) |
| `deduplication/migration-url` | 2A | The same page, **Session pooler** (port 5432). The same user and password |
| `deduplication/database-ca-pem` | 2A | Supabase, Database settings, SSL configuration, download the certificate |
| `scraper/session` | **2B only** | Cookie-Editor, export as JSON with the authorized account signed in |
| `scraper/sources` | **2B only** | A copy of `services/scraper-service/sources.example.json` with real public groups, the written reason and its dates |
| `enrichment/groq-api-key` | Optional | Groq console. **Without it Enrichment uses `local-rules`** |
| `reports-service/ecs/GROQ_API_KEY` | 2A | Nothing to do: it came back with the backup |

```powershell
$tool = '.\scripts\provision-integration-secrets.ps1'
& $tool -Action Save -Name deduplication/url
& $tool -Action Save -Name deduplication/migration-url
& $tool -Action Save -Name deduplication/database-ca-pem -File 'D:\private\supabase-ca.crt'
& $tool -Action Save -Name enrichment/groq-api-key      # optional
& $tool -Action Check -Without scraper
```

- Paste the addresses as Supabase shows them, with the real password. If it has special characters, URL encode them. The program adds the TLS options.
- **The two values of the Scraper wait for 2B.** In 2A that service is off, so its cookies are not sent to AWS. Before 2B, save them with `-File`, outside the repository, and run
  `Check` without `-Without`. Export the session shortly before, because it expires. Only the cookies of `facebook.com` are kept.
- Do not paste any value in a chat, an issue or a file of the repository.
- The Supabase project must be active, with the extension `vector` available. The free plan pauses it after about seven days.

## 2. Preflight without AWS

```powershell
$repo      = 'C:\Projects\HuellaMap\.claude\worktrees\HM-57-new-account'      # dev with these corrections
$candidate = 'C:\Backups\HuellaMap\qa\candidate-caf81fe-run-52867503006-1'
$output    = 'C:\Projects\HuellaMap-qa-190932707962'
$account   = '190932707962'
$qa        = @('--environment', 'qa', '--account', $account)
Set-Location $repo

git fetch origin
git status --short                                                        # empty
git diff --stat origin/qa -- infrastructure/terraform infrastructure/data-host services frontend   # feed.py of the Scraper tests, and the two files of the Organization rule
python scripts\qa-deployment-freeze.py status                             # FROZEN
python scripts\candidate-evidence.py verify-archives $candidate
(Get-FileHash "$candidate\candidate.json").Hash                           # CF1D9B4D6F6EF4EA788DD35BAFFAF2C4AE6C60403FFDD2B6BCE7FF706E057AF3
docker info --format '{{.ServerVersion}}'
.\scripts\provision-integration-secrets.ps1 -Action Check -Without scraper
```

- [ ] Every value is the expected one. The candidate is approved but **not sealed**.
- [ ] Both backups have a second copy on another disk: `20261225T002245Z` and `20261231T024642Z`.
- [ ] At least 4 GB of memory and 15 GB of disk are free. Close games and heavy programs: low memory stopped the first `up` of session 1.
- [ ] The lab page shows the balance and at least 3 h 50 min.

## 3. Session 2A: rebuild and upgrade

Load the passphrase as in [session 1](qa-migration-session-1.md#2-passphrase-and-credentials-never-on-the-screen), renew the credentials of the profile `huellamap-qa-v2`, and then:

```powershell
$env:AWS_PROFILE = 'huellamap-qa-v2'; $env:AWS_REGION = 'us-east-1'
aws sts get-caller-identity --query Account --output text                 # 190932707962
aws iam get-role --role-name LabRole --query 'Role.AssumeRolePolicyDocument.Statement[].Principal.Service' --output json
python scripts\clean_account.py session @qa --remaining 03:50             # the time of the lab page
.\scripts\provision-integration-secrets.ps1 -Action Publish -Account $account -AwsProfile huellamap-qa-v2 -Without scraper
python scripts\clean_account.py integration @qa --set map=on --set organization=on --set enrichment=on --set deduplication=on
python scripts\clean_account.py up @qa --release $candidate
```

- The Scraper stays off: its image, its database and its secrets come in 2B, with collection on demand. The candidate does not change; `up` only installs the services that are on.
- `up` recovers the snapshot of session 1 and compares every row **before** it starts a service. If the rows differ, stop.
- The account has no sealed release, so it accepts this candidate. Its images are compared with the approved content.
- Reports then migrates from version 8 to 11. There is no way back to the four-service release on that database: the way back is the backup.

- [ ] `0 mismatches`, `The services use the approved image digests` and `A second plan shows no changes`.
- [ ] Memory of the data host, below.

```powershell
$balance = Read-Host "USD left, from the lab page"
python scripts\validate_reconstruction.py capture --account $account --label nine-services --output "$output\captures" --balance $balance
```

This is the new baseline. The captures of session 1 have four services, so do not compare with them.

### Continue the attempt of 2026-12-31

The first attempt stopped in the step of the services: a rule of the load balancer admits five values, and the one of Organization had six (two paths and four methods). Now it is two
rules with the same paths and methods. The images and the candidate do not change. The data was already restored and compared (180 tables, 0 mismatches), and `contain` stopped
everything without deleting it. There was no quarantine, backfill or new backup.

With new credentials in the profile and the passphrase loaded, do not publish the secrets or run `integration` again:

```powershell
python scripts\clean_account.py session @qa --remaining 03:55             # the time of the lab page
python scripts\clean_account.py up @qa --yes --release $candidate         # --yes: it does not ask, and still refuses to delete protected resources
```

- It starts RDS and the hosts, does not restore the data again, and creates what was missing. The first plan must not remove or replace a protected resource.
- If an interrupted attempt left its lock, check that no `python` or `terraform` is running, and use `unlock`.
- Keep the window active. Low memory with an idle session stopped `up` once.
- Its duration does not count for HM-57.

## 4. Session 2A: projections

```powershell
$parkLog = '/ecs/huellamap-qa-database-bootstrap'
python scripts\park-seed-events.py --account $account                     # only checks
python scripts\park-seed-events.py --account $account --apply
aws logs filter-log-events --log-group-name $parkLog --filter-pattern EVIDENCE --query 'events[].message' --output text   # the same sha256 in every line
python scripts\clean_account.py events @qa --set search_consumer=on --set analytics_consumer=on --set map_consumer=on
python scripts\clean_account.py events @qa --set outbox=on --set backfill=on
```

The backfill has no public route. Open a temporary path from the data host to the private load balancer, and keep this second window open:

```powershell
$env:AWS_PROFILE = 'huellamap-qa-v2'; $env:AWS_REGION = 'us-east-1'
$data = aws ec2 describe-instances --filters 'Name=tag:Name,Values=huellamap-qa-data' 'Name=instance-state-name,Values=running' --query 'Reservations[0].Instances[0].[InstanceId,SecurityGroups[0].GroupId]' --output json | ConvertFrom-Json
$lb = aws elbv2 describe-load-balancers --names huellamap-qa-reports-in --query 'LoadBalancers[0].[DNSName,SecurityGroups[0]]' --output json | ConvertFrom-Json
$rule = aws ec2 authorize-security-group-ingress --group-id $lb[1] --protocol tcp --port 443 --source-group $data[1] --query 'SecurityGroupRules[0].SecurityGroupRuleId' --output text
try {
    aws ssm start-session --target $data[0] --document-name AWS-StartPortForwardingSessionToRemoteHost --parameters "host=$($lb[0]),portNumber=443,localPortNumber=18443"
} finally {
    aws ec2 revoke-security-group-ingress --group-id $lb[1] --security-group-rule-ids $rule
}
```

In the first window, with a **new** job number, because the old ones came back as finished and would send nothing. The script asks for the token of an `ADMIN`, hidden, valid for five minutes:

```powershell
& 'C:\Projects\HuellaMap-qa-backfill.ps1' -JobId ([guid]::NewGuid()) -Port 18443
```

Then press Ctrl+C in the second window. **Check that the rule is gone**: Terraform does not know it, and it can block the teardown.

```powershell
aws ec2 describe-security-group-rules --filters "Name=group-id,Values=$(aws elbv2 describe-load-balancers --names huellamap-qa-reports-in --query 'LoadBalancers[0].SecurityGroups[0]' --output text)" --query 'SecurityGroupRules[?!IsEgress].ReferencedGroupInfo.GroupId'
python scripts\clean_account.py events @qa --set backfill=off
```

### Validate

```powershell
python scripts\park-seed-events.py --account $account --verify
aws logs filter-log-events --log-group-name $parkLog --filter-pattern PROPAGATION --query 'events[-1].message' --output text
aws logs filter-log-events --log-group-name $parkLog --filter-pattern ISOLATION --query 'events[-1].message' --output text
```

```powershell
$site = 'https://qa.huellamap.dynv6.net'
(Invoke-RestMethod "$site/api/search/reports?size=1").totalElements
(Invoke-RestMethod "$site/api/map/reports?west=-82&south=-6&east=-74&north=2&zoom=7").total
```

In a Session Manager session of the data host:

```bash
for group in search-service analytics-service map-service; do
  sudo docker exec huellamap-kafka /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server localhost:9092 --describe --group "$group"
done
sudo docker stats --no-stream; free -m
```

| Check | Expected |
|---|---|
| Backfill | `complete`, with 131 reports enqueued |
| The 131 reports | `reports=131 snapshots=131 waiting=0 seed_released=0 analytics=131 map=131 quarantined=0+0`. Run it before the business checks, which create more reports |
| Database isolation | `ISOLATION` ends with `none`: no application role can enter the database of another service |
| Consumers | Lag 0 in the three groups |
| Search | The visible reports: 56 on 2026-12-31, 54 from 01-04 to 01-12, 49 from 01-16 to 01-20, 48 on 01-24, when nobody creates or closes one |
| Map | The same number, less the reports without a location |
| Analytics | The dashboard of an authorized user agrees with the Reports counts of a complete month |

The backup of the four old services had 131 reports: 68 published, 53 closed and 10 removed. A closed or expired report is correctly absent from Search and Map.
**Do not report the projections as validated until all rows of this table pass.**

## 5. Session 2A: business checks

Load the six `QA_E2E_*` values from the DPAPI file, as in session 1 but for the three accounts, and run:

```powershell
python tests\e2e\test_reports_api_e2e.py
python tests\e2e\test_qa_browser_smoke.py
python tests\e2e\test_qa_integration_e2e.py
```

The third one creates five reports, so read the counts of block 4 first. By hand, with a named person as witness:

- [ ] Map: markers and density without a session; a filter changes both.
- [ ] Organization: an administrator approves a membership; a member publishes for it; another user is refused. Then a small batch, twice with the same key, creates its reports once. It needs
  `events --set organization_batches=on`.
- [ ] The routes of Organization, Enrichment and Deduplication answer 401 without a token and 403 without the role.
- [ ] The report of HM-57 and its photo are identical (`validate_reconstruction.py report check`, now with `--search`).

`test_integrated_services_e2e.py` only runs on the candidate stack. It does not replace these checks.

## 6. Backup and teardown, in both sessions

**Start with at least 1 h 25 min left, whatever is pending.** The previous teardown took 62 minutes, and this one saves two more databases.

```powershell
$balance = Read-Host "USD left, from the lab page"
python scripts\validate_reconstruction.py capture --account $account --label before-down-2a --output "$output\captures" --balance $balance
python scripts\clean_account.py down @qa --output "$output\backups"
python scripts\validate_reconstruction.py capture --account $account --label down-2a --output "$output\captures" --balance $balance
python scripts\validate_reconstruction.py compare "$output\captures\capture-before-down-2a.json" "$output\captures\capture-down-2a.json"
```

- `down` saves the databases of RDS (seven in 2A, eight with the Scraper), the photos and the data volume, and rehearses the restoration before it destroys anything.
- **Supabase is not in that backup.** With QA already down nothing writes to it, so save it then, without AWS, with `scripts/supabase-backup.py` ([steps](hm-68-qa-integration.md#supabase)).
- Every backup is a new folder. Do not delete the two previous ones, their copies in S3 or the snapshots.
- If the time runs out: `python scripts\clean_account.py contain @qa`. The load balancers still cost money, and AWS starts RDS again after seven days.

## Result of session 2A

Two attempts on 2026-12-31. The first one ended with `contain` at the step of the services. The second one continued it, with the candidate `caf81fe` (not sealed) and the correction of #271, which
is only infrastructure: the images did not change.

| Check | Result |
|---|---|
| Deployment | Nine services with the approved digests. `A second plan shows no changes` |
| Memory of the data host | 4.0 GB available after the backfill |
| Held events of the seed | 140 parked, with the same SHA-256 before and after |
| Propagation | `reports=131 snapshots=131 waiting=0 seed_released=0 analytics=131 map=131 quarantined=0+0`, lag 0 in the three groups |
| Isolation of the databases | `none` |
| Search and Map | 56 and 51. Exactly 51 of the 56 have a location |
| Temporary rule of the tunnel | Used twice, and its absence confirmed after each one |
| Reports, browser and integration suites, and the report of HM-57 in Search | Pass |
| Gateway without a token, and without the role | 401 and 403 in Enrichment and Deduplication; 401 in Organization |
| Organization | Application, approval by the owner as `ADMIN`, a batch of four rows (three reports, one explained), and repetition without duplicates |
| Queues of RabbitMQ | Empty, with no dead letters |

**Backup and teardown.** Backup `20261231T185610Z`: 7 databases, 68 photos, 53 parameters, restoration rehearsed with 0 mismatches, and a copy in S3. The database of Deduplication, in Supabase, has its
own backup, `supabase-20261231T184939Z`. `down` took 45.7 minutes (stop 7.7, backup 16.4, destroy 20.0) and destroyed 277 resources. No host, database, load balancer or address remains.
**It is not an HM-57 cycle**: `up` had interruptions, and `down` exceeds the criterion of 35 minutes.

Not covered: external posts, the model provider, exports and the webhook of Organization, Analytics against a complete month by its API, load, seal and rollback.

**Analytics against complete months, from the backup.** The databases of Reports and Analytics of `20261231T185610Z` were restored without network and compared by month (Ecuador), type, species, status and
reason: 140 reports, 57 groups, 0 differences. August to November are complete months. By the API it is still pending, below.

| Finding | Correction |
|---|---|
| The last check of `up` asked for the density of Map without its viewport, so Map answered 400 and `up` waited | The check sends the viewport, and the simulated service refuses it without one |
| The tunnel closes after 20 minutes without use | Open it when the `ADMIN` is present, or send a request through it every minute |
| `compare` said NO-GO after `down`: `platform/data-host-d8cc9cc98568.json.gz` disappeared from the bucket of the photos | It is configuration that Terraform creates and deletes with the data host. It is now a note, only for that name and only with QA down. The 68 photos did not change |
| The E2E suites share the port of the local sign-in | Run them one after another |

### Why `down` took 45.7 minutes

Times of the files, the log and the guards of that run. The criterion of HM-57 is 35 minutes.

| Part | Minutes | What it does |
|---|---:|---|
| Stop | 7.7 | Drains the services, and then stops the data host |
| Dumps and snapshots | 5 | Seven databases, RDS and the volume |
| Photos | 4 | 68 photos, two requests each, one after another |
| Copy in S3 and its versions | 4 | One upload, and then 152 requests, one after another |
| Rehearsal and first verification | 3 | 8 seconds of restoration. The rest is the verification |
| Evidence, plan and second verification | 6 | 1.2 of logs |
| Deletion protection of RDS | 2 | A plan and an apply |
| New plan and third verification | 8 | Right before the destruction |
| Destruction | 4 | 277 resources |

**The main cause is not AWS or the destruction.** Every verification asks S3 for the version and the SHA-256 of 151 files, and each request starts the AWS CLI again: 1.9 s one by one, and 0.6 s each with six
at the same time, measured on this computer. The three verifications, the versions and the photos are about 740 requests, 15 to 20 minutes.

**Correction, approved by the owner on 2026-12-31:** the same requests, at most six at a time (`REQUESTS` in `clean_account.py`). It covers the three verifications, the record of the versions and the download of the
photos. No check disappears: the exact versions, the SHA-256, the rehearsal, the stopped tasks and the protection of RDS stay as they are.

- The first failure stops the teardown with its real cause, and no other request starts.
- An answer without its version is refused. Without its checksum, the file is downloaded and hashed.
- The verification has to return every file of the manifest. If not, nothing is destroyed.
- The AWS CLI already repeats a request after a 503 or a dropped connection. A checksum or version that differs is never repeated.
- After a failure, `down` starts the verification again from the first file.

It should save 10 to 13 minutes, which leaves `down` between 33 and 36. **This is an estimate:** the criterion of 35 minutes needs a real run, and the checks are not reduced to reach it.

It is **not recommended** to stop the data host while the last services drain: a service could still write.

## 7. Session 2B: external posts

This session needs the candidate with the [collection on demand](hm-68-qa-integration.md#collection-on-demand). It is a **new** candidate, with its own four gates, and session 2A
did not use it.

1. Merge it into `dev`, open the promotion to `qa` and complete the four gates. Only `scraper-service` and the web are built again: the other eight images keep their archive.
2. Download the candidate and check it as in block 2, with the hash of its own `candidate.json`.
3. In the bindings of GitHub, `scraper-service` is now an ECS service with the container `api`, not `collect` ([table](clean-platform-delivery.md)).
4. With QA down, save the two values of the Scraper, `Check` and `Publish` without `-Without`, and turn it on with `integration @qa --set scraper=on`.
5. Start with `session`, then `up @qa --release <new candidate>`. It creates the database `scraper`, which 2A does not have.

Before anything else, compare with the captures of 2A. The expected differences are those of the Scraper (its ECS service, registry and certificate) and the image of the web. Then turn on `events --set external_reports=on` and,
as `ADMIN` in **Administración, Recolección**:

- [ ] The pending interval starts at most 36 hours back, and never before 2026-12-28. A user without the role sees nothing, and the API answers 403.
- [ ] Press the button. A second press, also from another window, is refused while the collection is active.
- [ ] It ends as `Completada`. The MQTT monitor shows the same end.
- [ ] Enrichment has the posts, Deduplication has their assessments, and no dead-letter queue has messages.
- [ ] Reports has them as `PENDING` or in review. **None was published without a person.**
- [ ] An `ADMIN` publishes one and rejects another. The published one reaches Search and Map.
- [ ] Collect again: the interval is about 15 minutes, and there are no repeated posts.
- [ ] In a source with approval by a moderator, look for a post approved late and compare its date with the one stored. If it is the date of its creation, raise
  `--scraper-overlap` with QA down.
- [ ] After the next restoration, the history and the coverage are the same, and the monitor shows the last state again.

If the session of the source is refused, stop there: do not try to avoid its controls. The rest of 2B does not depend on it.

### Checks that 2A left

Load the `QA_E2E_*` values as in block 5. `$t = 'tests\e2e\test_qa_new_services_e2e.py'`. Run each command after the previous one, because they share the port of the local sign-in.

| Check | Command | Needs |
|---|---|---|
| Analytics by its API | `python $t analytics 2026-11 38 13` | Nothing. 38 is the 42 reports of November without the 4 removed ones; 13 are closed. If somebody closes or removes one, read Reports again |
| Organization: batch and export | `python $t apply`, approve it as `ADMIN`, `python $t organization <id>` | `events --set organization_batches=on`, and off at the end |
| Organization: webhook | The same, with `--webhook-url https://<public address>` | A public HTTPS address that ends in this computer, on `127.0.0.1:8099`. **The owner chooses it**: a third party would see identifiers and totals, never the reports. The test refuses the first message, so the repetition is also checked |
| A published external post | `python $t external "<words of its text>"` | An `ADMIN` published it |

## 8. Session 2B: GitHub, release and seal

These values change only with authorization. Until then GitHub keeps the ones of the previous account, whose temporary credentials expired.

| Where | Value | Source |
|---|---|---|
| `qa` and `qa-terraform-apply` | `QA_ECS_BINDINGS` | `$output\github\qa-ecs-bindings.json`, ten entries: nine services and the web. Names, not secrets |
| `qa` and `qa-terraform-apply` | `QA_CLEAN_TFVARS_JSON` | `clean_account.py inputs`, **with the events in their final state and the backfill off**. A later change needs a new staged release |
| `qa` | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN` | Every session, by the script |
| `qa-terraform-apply` | `QA_TF_APPLY_ACCESS_KEY_ID`, `QA_TF_APPLY_SECRET_ACCESS_KEY`, `QA_TF_APPLY_SESSION_TOKEN` | Every session, below |
| `qa` | Six `QA_E2E_*`, and `QA_LIVE_INTEGRATION_E2E` = `true` | [qa-promotion.md](qa-promotion.md#3-e2e-credentials) |

The plan keys, the fingerprint, `PROJECTION_RDS_CA_SHA256` and everything of PROD stay the same. Save the old variables first, since they are not secret:

```powershell
$env:PYTHONUTF8 = '1'
foreach ($environment in 'qa', 'qa-terraform-apply') { foreach ($name in 'QA_ECS_BINDINGS', 'QA_CLEAN_TFVARS_JSON') {
    gh variable get $name --env $environment | Set-Content "$output\github\before-$environment-$name.json" -Encoding utf8 } }
cmd /c "python scripts\clean_account.py inputs --environment qa --account $account > $output\github\qa-clean-tfvars.json"
foreach ($environment in 'qa', 'qa-terraform-apply') {
    cmd /c "gh variable set QA_ECS_BINDINGS --env $environment < $output\github\qa-ecs-bindings.json"
    cmd /c "gh variable set QA_CLEAN_TFVARS_JSON --env $environment < $output\github\qa-clean-tfvars.json"
}
gh variable set QA_LIVE_INTEGRATION_E2E --env qa --body true
.\scripts\refresh-aws-credentials.ps1 -Environment qa -AwsProfile huellamap-qa-v2 -FromProfile -Scope both
```

The three of the Terraform environment, in Git Bash. No value is printed or passed as an argument:

```bash
aws configure export-credentials --profile huellamap-qa-v2 --format env-no-export | tr -d '\r' | while IFS='=' read -r name value; do
  case "$name" in AWS_ACCESS_KEY_ID|AWS_SECRET_ACCESS_KEY|AWS_SESSION_TOKEN) printf %s "$value" | gh secret set "QA_TF_APPLY_${name#AWS_}" --env qa-terraform-apply ;; esac
done
```

Then, in this order:

1. `python scripts\clean_account.py ready @qa --minutes 30`. It refuses without time for the release and a teardown.
2. `python scripts\qa-deployment-freeze.py off --apply`. Rollback stays disabled.
3. Deploy QA from `qa` with `stage_only`. The commit must be the exact tree of the candidate of 2B. `9fba2ab` does not have the correction of the Organization rule, so it cannot be used. Write down run, attempt and SHA-256 of `release.json`.
4. QA ECS Terraform release with those values. The images already run, so **the plan must have no changes. Any other plan is a reason to stop.**
5. Deploy QA without `stage_only`: verification, load, E2E and seal.
6. `python scripts\qa-deployment-freeze.py on --apply`, and then block 6.

If something fails after step 2, activate the freeze again and run `down`. The release stays unsealed; the images and the backups are not lost.

## Time, cost and memory

Estimates, from the times of session 1 and the calculations of [HM-68](hm-68-qa-integration.md#cost). Nine services were never deployed.

| Session 2A | Minutes | Session 2B | Minutes |
|---|---:|---|---:|
| Preparation and secrets | 10 | Preparation | 10 |
| `up`, with about 1.7 GB of new images | 55 to 65 | `up`, images already there | 45 to 55 |
| Capture and held events | 10 | External posts | 25 |
| Events, three applies, and backfill | 20 | GitHub, release and seal | 30 |
| Validation and business checks | 30 | Capture | 5 |
| Backup and `down` | 65 to 75 | Backup and `down` | 65 to 75 |
| **Total** | **190 to 210** | **Total** | **180 to 200** |

The lab gives about 230 usable minutes. Everything in one session would need 245 to 265, so it does not fit.

| Cost | USD |
|---|---:|
| Each hour with nine services | 0.63 to 0.72 |
| Each session of four hours | 2.50 to 2.90. Reserve 3.60 |
| Both sessions | 5.00 to 5.80. Reserve 7.20 |
| Each day with QA down | 0.30 |

Read the real balance before each session, and keep the emergency reserve of 1.50.

**Memory of the data host.** The limits add up to 6648 of 8192 MB on `t3.large`. After `up`, and again after the backfill, `free -m` must show at least 500 MB available and no container may
have been stopped for memory. Otherwise do not continue with the external posts. **`clean_account.py` has no option for `t3.xlarge`** (16 GB, about USD 0.083 more per hour): Terraform accepts it,
but the change needs its own reviewed correction. It is not improvised during a session.

**HM-57 times.** `down` took 62 minutes without its failed attempt, and the criterion is 35. With more databases it will not be shorter. These sessions are therefore not expected to count as cycles,
and #195 stays open.

## Stop

| Situation | Action |
|---|---|
| Wrong account, active workflow, or a balance that does not cover the session | Start nothing |
| Rows that differ, or a capture with a new loss or change | No further step. Keep the output |
| `park-seed-events.py` refuses | Do not turn on the outbox. The projections stay pending |
| A plan of the GitHub release with changes | Stop, freeze, `down` |
| 1 h 25 min left | `down`, whatever is pending |

## Result of session 2B

2026-12-31, accepted by the owner. **It is not an HM-57 cycle**: `up` took 45.3 minutes and `down` 73.3, over the limits of 45 and 35.

| Part | Result |
|---|---|
| Rebuild | 201 tables and 6016 rows, without differences |
| Release | `qa-1fce6b815c33-53060814051-1`, sealed with the four gates. The Live Load and Live E2E jobs passed |
| Collection on demand | The button, the history, the 36 hours and the telemetry worked. Facebook ended the session in the second source: 1 post, 1 of 6 sources |
| Organization batch and export | 10 checks passed. The script failed at its final sign-in, and the cleanup was done apart |
| Backup | `20270101T004901Z` with 162 files, and `supabase-20270101T015211Z`. Both verified |
| Teardown | 304 resources. Nothing disposable remains, and the workflows are frozen |

Not validated: a complete or second collection, the moderation of an external post in QA, the webhook, and the real rollback.

### Why `down` took 73.3 minutes

It ran before the correction of #275.

| Part | Minutes |
|---|---:|
| Requests of the AWS CLI, one after another, about 3.2 s each: photos 7.9, versions 9, and three verifications of 9.3 | 45 |
| Stop. The services ended in three minutes, and the load balancers kept draining for 300 s | 8.4 |
| Dumps and snapshots | 7.1 |
| Terraform destroy | 6 |
| Deletion protection of RDS and the rest | 7 |

The first row goes six at a time since #275. In QA the target groups now drain for 30 s, which is longer than any request of these services. PROD keeps 300 s.

### The 0.74 % of the load gate

21 of 2806 requests failed. 20 failed at the same moment with `lookup ... server misbehaving`, in the DNS of the GitHub runner, and one reached the limit of 10 s. QA answered 2785 of the 2785 requests that it received.
The gate now resolves the address before it starts and gives it to k6. **The limits are the same**, and a host without an address still stops the job.

### External posts with the historical dataset

Facebook was not used again. Instead, 60 historical posts of the verified groups went through a local disposable stack with the images of the sealed release. Each text passed the two privacy layers of the Scraper again, 4 more
were discarded because they could still have contact data, and no photo was sent to Groq.

- Scraper: 60 stored and 60 sent. MQTT: start, heartbeat, progress and end.
- **Groq answered null to every field of every post.** The cause was in the instructions, and the correction is in #283. With it, 44 of the 60 were relevant, all 44 with a type and 38 with a species.
- Deduplication found 3 exact and 2 probable duplicates, and 1 related post. The sample had repeated texts on purpose.
- Reports kept the 44 for a person. An `ADMIN` published one, added a copy as its source, rejected another and withdrew the first. The others got 401 or 403, and turning on the automatic publication got 409.
- No message reached a dead-letter queue.

Nobody labelled these posts, so this **does not measure accuracy**. Among the 16 discarded texts, 3 mention an adoption and one a search, and they were not reviewed by a person. Photos were not tested.

The next steps are in [final acceptance](final-acceptance.md).
