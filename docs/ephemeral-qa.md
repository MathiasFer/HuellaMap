# Ephemeral QA

QA is destroyed at the end of a work session and rebuilt at the start of the next one. The data, the approved images, the network
and the certificate stay. PROD is permanent: it has one state and no teardown.

**Status:** tested with simulated accounts and local Terraform. No step has run in AWS yet. The targets are 15 to 30 minutes for `up`
and at most 30 for `down`, both **pending until HM-57 measures them**. HM-55 adds the protection against sessions that expire.

## What stays and what is rebuilt

| Stays | Where |
|---|---|
| Network, registry, certificate, photo bucket policies, data volume (Kafka, Elasticsearch and their CA) | State `clean-persistent/qa.tfstate` |
| Photos, backups, Terraform state and progress file | S3 buckets, created outside Terraform |
| Secrets and active release | SSM Parameter Store |
| RDS and data volume snapshots | Created by `backup`, never deleted automatically |

Everything else is in `clean-platform/qa.tfstate` and is destroyed: load balancers, ECS, RDS, hosts, API Gateway, security groups and
log groups. `down` first saves the CloudWatch logs and the deployment evidence. The container logs of the hosts (Kafka, Elasticsearch,
n8n and the storage broker) stay on their disks and are lost.

While QA is down, the volume, snapshots, S3 and registry still cost money. The amount is measured in HM-57.

## Every session

Start the Academy lab, refresh its credentials, sign in with `gh` and set the backup passphrase (`HUELLAMAP_BACKUP_PASSPHRASE`, or type it).

```
python scripts/clean_account.py up --environment qa --account <number>
python scripts/clean_account.py down --environment qa --account <number> --output <folder outside the repository>
```

Leave time for `down` before the session ends. Both commands show each plan and ask before applying it. `--yes` accepts all of them.

### up

1. Checks the account, takes the lock and checks that no deployment is running.
2. Checks that the last backup and the images of the sealed release exist. It never builds an image.
3. Applies the persistent stack, which may not delete anything, and creates RDS from the snapshot.
4. Compares every table of the five databases with the backup, before any service can write.
5. Starts the data host, updates dynv6 with the token in SSM, and starts Identity, the storage broker and the services.
6. Checks HTTPS, the image digests and a second plan without changes. Only then the workflows can deploy again.

The storage broker hosts keep the address of their load balancer, so a new load balancer replaces them.

### down

1. Accepts only the QA account of `targets.json`. Takes the lock and refuses if a deployment is running or waits for an approval.
2. Plans the destruction first. A plan that is refused stops nothing and costs no backup.
3. Stops the services and the data host, so the databases, Kafka and the photos agree with each other.
4. Makes a backup, restores its dumps in a local container, compares every row, and checks the S3 copy and both snapshots.
5. Saves the evidence that nothing can rebuild: every CloudWatch log group of the state, the ECS services with their events and task
   definitions, the state and the list of resources to destroy. It is encrypted in `evidence-<time>` and copied to `evidence/<time>` in
   the backup bucket. If this fails, nothing is destroyed.
6. Switches off the deletion protection of RDS, in a plan that may change nothing else.
7. Plans the destruction again, checks it, asks, and applies exactly that plan. Slow network interfaces are retried.
8. Checks that nothing billable is left and that every persistent resource still exists.

The plan is refused if it contains a persistent resource, a type that is not in the list of `scripts/disposable.py`, another
account or environment, or anything that is not a deletion. A new resource type must be classified there; a test requires it.

RDS no longer has `prevent_destroy` in QA. These checks and its deletion protection replace it. In PROD the module still blocks it.

## When something fails

| Situation | What to do |
|---|---|
| Interrupted command, or expired session | Refresh the credentials and repeat the same command. It continues |
| "is running since ..." | Another computer has the lock, or it stopped. Confirm that nobody is working, then `unlock` and repeat the command |
| The backup or the rehearsal fails | Nothing was destroyed. Repeat `down`, or `up` to start the services again |
| "A teardown is not finished" | Repeat `down`. It uses the same verified backup |
| "still exist and cost money" | Look at the listed resources in AWS. Repeat `down` |
| "The restored data does not match the backup" | No service has started. Repeat `down`, then `up --restore <backup folder>`, which uses the dumps. Then run the Search and Analytics backfill |
| The registry does not hold an image | `up --release <folder>` with the candidate of the sealed release |
| A workflow says that QA is not running | Run `up` before deploying. Staging with `stage_only` works while QA is down |

`status` shows the state, the backup in use and the minutes of each step of the last ten runs.

## Separate the states of the current QA (once)

This moves entries between Terraform states. No AWS resource changes.

1. Without `--apply`, `split` rehearses on copies of both states and plans them. It fails if a persistent resource would change:

   ```
   python scripts/clean_account.py split --environment qa --account <number>
   ```

2. Repeat it with `--apply`. The original state is kept in `clean-platform/qa.before-split.tfstate`, and the bucket has versions. The
   persistent state is written first: after an interruption a resource can be in both states, never in none. Repeat the command.
3. Set the output of this command as `QA_CLEAN_TFVARS_JSON` in the `qa` and `qa-terraform-apply` environments:

   ```
   python scripts/clean_account.py inputs --environment qa --account <number>
   ```

4. Run `down` and then `up`. The workflows stay blocked until `up` finishes.

The hash of the inputs changes, so the workflow rollback refuses the releases sealed before the separation. That is intended: their
evidence belongs to another Terraform configuration, and a sealed manifest is never edited. Meanwhile:

- `up` installs the active release from its sealed digests, also if it was sealed before.
- To make an older version available for rollback again, stage its approved candidate and pass the normal flow and its gates. It then
  has a new seal for the current configuration. Its images are not built again.
- The rollback works as before between releases sealed after the separation. Do it once after the migration, before relying on it.

To go back before the first `down`, push the copy of the original state, remove `persistent`, `lifecycle` and `certificate_arn`
from the progress file, and use the previous version of the code. After a `down`, go forward with `up`.

## Public name

The operational name is `qa.huellamap.dynv6.net`. `up` updates it because every rebuild has a new load balancer. The university name
depends on its DNS administrator: it needs, once, a CNAME to the dynv6 name and its certificate validation record. Until then it
does not work, and QA does not depend on it.
