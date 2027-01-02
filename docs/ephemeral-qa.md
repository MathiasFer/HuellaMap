# Ephemeral QA

QA is destroyed at the end of a work session and rebuilt at the start of the next one. The data, the approved images, the network
and the certificate stay. PROD is permanent: it has one state and no teardown.

**Status:** two consecutive cycles met the time and data criteria on 2027-01-01 ([results](final-acceptance.md#attempts-of-2027-01-01)). The lifecycle is **not
declared operational yet**: the real rollback and the independent review are pending. The first runs were on 2026-12-24 ([results](hm-57-reconstruction-validation.md#results-of-session-b)). The targets are 45 minutes for `up` and 35 for `down` since the
[revision of 2026-12-24](hm-57-acceptance-criteria.md); 30 stays as an optimization goal.
Session 2B recorded a real teardown and verified backups, but its 45.3-minute rebuild and 73.3-minute teardown did not qualify. See [session 2B evidence](qa-migration-session-2.md#result-of-session-2b).

The services of Sprint 3 and 4 are optional and off by default for a clean bootstrap. They were enabled for session 2B. Select the approved topology and sealed release for the current session. See [new services](hm-68-qa-integration.md) and [final acceptance](final-acceptance.md).

## What stays and what is rebuilt

| Stays | Where |
|---|---|
| Network, registry, certificate, photo bucket policies, data volume (Kafka, Elasticsearch and their CA) | State `clean-persistent/qa.tfstate` |
| Photos, backups, Terraform state and progress file | S3 buckets, created outside Terraform |
| Secrets and active release | SSM Parameter Store |
| RDS and data volume snapshots | Created by `backup`, never deleted automatically |

Everything else is in `clean-disposable/qa.tfstate` and is destroyed: load balancers, ECS, RDS, hosts, API Gateway, security groups and
log groups. `down` first saves the CloudWatch logs and the deployment evidence. The container logs of the hosts (for example, Kafka, Elasticsearch,
n8n and the storage broker) stay on their disks and are lost.

While QA is down, the volume, snapshots, S3 and registry still cost money. The amount is measured in HM-57.

## Every session

Start the Academy lab, refresh its credentials, sign in with `gh` and set the backup passphrase (`HUELLAMAP_BACKUP_PASSPHRASE`, or type it).
Then copy the remaining time that the lab page shows. Without it `up`, `down` and the deployments refuse to start.

```
python scripts/clean_account.py session --environment qa --account <number> --remaining 03:55
python scripts/clean_account.py up --environment qa --account <number>
python scripts/clean_account.py down --environment qa --account <number> --output <folder outside the repository>
```

Keep `session --watch` open in another terminal: it says when `down` must start. Both commands show each plan and ask before applying it. `--yes` accepts all of them.

### Session time

AWS does not say when an Academy session ends, so the lab page is the only source. If you extend or restart the lab, record the time
again; it also works while another command runs. `session` without a time shows the minutes left, also without credentials.

| Operation | Starts only if there is time for |
|---|---|
| `up` | Itself and a complete teardown. It checks again before each step, and stops while a teardown is still possible |
| Deployment workflows | The deployment (20 or 30 minutes) and a complete teardown |
| `events`, `split` | Themselves and a complete teardown |
| `down` | The verified backup. It then checks if the destruction also fits |

- **Estimates.** 40 minutes for `up` and 40 for `down` until there are real runs. Then, a quarter more than the slowest of the last three,
  and never below half of the first estimate. HM-57 measures them.
- **Reserve.** The last 10 minutes are never used. `--reserve N` changes it.
- **Warnings.** `--watch` warns 30 and 15 minutes before the last moment for `down`, at that moment, and at the end. It needs no AWS.
  With `HUELLAMAP_ALERT_WEBHOOK` (an https address of your own, for example n8n outside QA or a chat) it also sends each warning and refusal.
- **Record.** Every decision is printed and kept with its time and reason in `.bootstrap/<environment>-<account>/guards.log`. `down` saves it with
  the evidence.

There is no option to skip these checks.

### up

1. Checks the account, takes the lock and checks that no deployment is running.
2. Checks the SHA-256 and the version of every file of the last backup, its snapshots, and that the images of the sealed release exist. It never builds an image.
3. Applies the persistent stack, which may not delete anything, and creates RDS from the snapshot. The data host starts at the same
   time, with Kafka and Elasticsearch only, and the DNS records are published while the databases are prepared.
4. Compares every table of the restored PostgreSQL databases present in the backup before enabling application writers. The historical profile has five databases. The nine-service profile can also include Map, Organization and Scraper. Check MongoDB and Supabase using the separate evidence described in the [HM-68 recovery notes](hm-68-qa-integration.md#backup-reconstruction-and-rollback). The PostgreSQL comparison does not cover either store.
5. Publishes the address of the verified database (`data/database-host` in SSM). Until then the data host does not start n8n, RabbitMQ
   or MongoDB. Identity starts at the same time, because it only needs RDS. The storage broker and the other services wait for the
   data host.
6. Checks HTTPS, the image digests and a second plan without changes. Only then the workflows can deploy again.

The storage broker hosts keep the address of their load balancer, so a new load balancer replaces them.

### down

1. Accepts only the QA account of `targets.json`. Takes the lock and refuses if a deployment is running or waits for an approval.
2. Plans the destruction first. A plan that is refused stops nothing and costs no backup.
3. Stops the services and the data host, so the databases, Kafka and the photos agree with each other. It waits until AWS says that every
   observed task is STOPPED, which takes about 5 minutes more while the load balancers drain: until then they can still write.
   A missing task description does not confirm shutdown. Standalone `backup` also refuses while any observed task remains unconfirmed.
4. Refuses to continue if any other session is open in the databases, before and after reading them. Only then it creates the snapshots.
   Makes a backup, restores its dumps in a local container, compares every row, and checks the S3 copy and both snapshots.
5. Saves the evidence that nothing can rebuild: every CloudWatch log group of the state, the ECS services with their events and task
   definitions, the state and the list of resources to destroy. It is encrypted in `evidence-<time>` and copied to `evidence/<time>` in
   the backup bucket. If this fails, nothing is destroyed.
6. Asks for confirmation, then rechecks the encrypted snapshots, the recorded version IDs and the SHA-256 of every file, downloaded from S3, before
   switching off RDS deletion protection. That plan may change nothing else.
7. Plans the destruction again, rechecks the backup, and applies exactly that plan. Slow network interfaces are retried.
8. Checks that nothing billable is left and that every persistent resource still exists.

The plan is refused if it contains a persistent resource, a type that is not in the list of `scripts/disposable.py`, another
account or environment, or anything that is not a deletion. A new resource type must be classified there; a test requires it.

RDS no longer has `prevent_destroy` in QA. These checks and its deletion protection replace it. In PROD the module still blocks it.

New photo archives store the exact S3 key in encrypted metadata alongside the ciphertext, using the SHA-256 of the key as the
archive filename. Restore also accepts legacy photo archives. Older archives retain the limitations of their original filename encoding.

## When something fails

Expired credentials and the end of the session look the same in AWS. The commands use the recorded time to tell them apart. After either
of them no command can stop or delete anything, so nothing here depends on a last call to AWS.

| Situation | What to do |
|---|---|
| "credentials ... expired, but the session has N minutes left" | Copy them again from the lab page and repeat the same command |
| "The Academy session ended" | Start the lab, copy the credentials, record the new session and repeat the same command |
| "The lab was probably stopped before its time" | AWS denies valid credentials. Check the lab page |
| Interrupted command | Repeat the same command. It continues |
| "An interrupted Terraform command left the lock" | Accept to remove it. The command holds the lock of QA, so nobody else is using it. It also uploads the state that Terraform could not save |
| "CLEANUP NOT CONFIRMED" | Temporary dumps stayed in a private bucket. The next `down`, `up` or `backup` deletes them |
| "There is no time for ..." | See [Emergency](#emergency) |
| "is running since ..." | Another computer has the lock, or it stopped. Confirm that nobody is working, then `unlock` and repeat the command |
| The backup or the rehearsal fails | Nothing was destroyed. Repeat `down`, or `up` to start the services again |
| "A teardown is not finished" | Repeat `down`. It uses the same verified backup |
| "still exist and cost money" | Look at the listed resources in AWS. Repeat `down` |
| "The old state path is open" | `up` closes it. Nobody may run an older workflow until then |
| "The old state path holds a real Terraform state" | An older workflow or script wrote it. Stop and compare it with AWS: it can own a second network |
| "The restored data does not match the backup" | Keep QA frozen and application writers off. Preserve the mismatch report and the verified recovery point. Review whether `down` is safe in the current state before using the documented `up --restore <backup folder>` path. Verify restored data before resuming consumers or using the controlled projection recovery runbook |
| The registry does not hold an image | `up --release <folder>` with the candidate of the sealed release |
| A workflow says that QA is not running | Run `up` before deploying. Staging with `stage_only` works while QA is down |

`status` shows the state, the backup in use and the minutes of each step of the last ten runs.

## Emergency

When a teardown does not fit, `down` stops the services, the hosts and RDS by itself, and destroys nothing. The same is available at any
moment and deletes no data. The requests take seconds. Then it asks AWS for the real states, repeats what did not work, and waits up to
20 minutes or until the session ends (RDS took about 9 minutes to stop on 2026-12-23):

```
python scripts/clean_account.py contain --environment qa --account <number>
```

1. If a deployment is running, cancel it in GitHub. If a lock of a stopped computer remains, use `unlock`.
2. Run `contain`. Only "AWS confirms ..." and exit code 0 mean that everything is stopped. Otherwise it lists what AWS still reports, or
   what could not be confirmed because the session ended. Those may continue to cost money.
3. The load balancers still cost money. Add `--delete-load-balancers` to delete only the ones of QA. `up` creates them again.
4. If the session ends first, close the lab. Services, RDS and load balancers may continue to cost money until the next session.
5. In the next session, run `down` first. It reuses the backup only if nothing could write after it; otherwise it makes another one.

Containment is not a teardown. The disks, snapshots, addresses and registry still cost money, AWS starts a stopped RDS after 7 days, and a
new lab session starts the hosts again.

## Separate the states of the current QA (once)

This moves entries between Terraform states. No AWS resource changes.

1. Record the session. Without `--apply`, `split` rehearses on copies of both states and plans them. It fails if a persistent resource would change:

   ```
   python scripts/clean_account.py split --environment qa --account <number>
   ```

2. Freeze the deployments ([how](hm-57-reconstruction-validation.md#deployment-freeze)) and repeat it with `--apply`. The original state is kept in `clean-platform/qa.before-split.tfstate`, and the bucket has versions. Then the
   old path `clean-platform/qa.tfstate` is closed with a file that Terraform refuses, so a workflow without the separation cannot plan or
   apply. The two new states are written last. After an interruption, repeat the command: it continues from the copy.
3. Set the output of this command as `QA_CLEAN_TFVARS_JSON` in the `qa` and `qa-terraform-apply` environments:

   ```
   python scripts/clean_account.py inputs --environment qa --account <number>
   ```

   It has a new format, so the workflows from before the separation refuse it.

4. Run `down` and then `up`. The workflows stay blocked until `up` finishes.

The hash of the inputs changes, so the workflow rollback refuses the releases sealed before the separation. That is intended: their
evidence belongs to another Terraform configuration, and a sealed manifest is never edited. Meanwhile:

- `up` installs the active release from its sealed digests, also if it was sealed before.
- To make an older version available for rollback again, stage its approved candidate and pass the normal flow and its gates. It then
  has a new seal for the current configuration. Its images are not built again.
- The rollback works as before between releases sealed after the separation. Do it once after the migration, before relying on it.

To go back before the first `down`, copy the original state over the closed path, delete the two new states, remove `persistent`, `lifecycle` and `certificate_arn`
from the progress file, and use the previous version of the code. After a `down`, go forward with `up`.

## Public name

The operational name is `qa.huellamap.dynv6.net`. `up` updates it because every rebuild has a new load balancer. The university name
depends on its DNS administrator: it needs, once, a CNAME to the dynv6 name and its certificate validation record. Until then it
does not work, and QA does not depend on it.
