# Building and replacing an AWS account

AWS Academy accounts are temporary. QA or PROD can be rebuilt in a new one with the same code, the same images and one
command, `scripts/clean_account.py`. The account number, the public name and the backup are arguments, and everything else is
calculated from them or read from AWS. Only `targets.json` changes in Git: the workflows and `down` accept no other account.
The move of QA to its next account is prepared in [qa-account-migration.md](qa-account-migration.md).

Tested offline with simulated accounts and an empty state, and `backup` in the real QA account. **`up --restore` has not been
tested in a real new account with this version.**

QA is also destroyed and rebuilt inside the same account in every session: see [ephemeral-qa.md](ephemeral-qa.md).

## Which situation is it?

| Situation | Sign | What to do |
|---|---|---|
| The session expired | "credentials are missing or expired" | Start the lab, refresh the credentials of the same account, repeat the same command |
| The account was replaced | "These credentials belong to account ..." | Use the new number in `--account`, with `--restore` |
| The command was interrupted | Any | Repeat the same command |

The command never continues in an account other than `--account`. Each account has its own Terraform state and its own
progress file, both in its bucket `huellamap-tfstate-<account>-us-east-1`.

## New account

Needs Python 3.12, Docker, Terraform 1.10 or later, AWS CLI 2 and, for backups, gpg.

1. Get the release: the `qa-candidate-<attempt>` artifact of an approved QA Candidate run, or
   `python scripts/clean_account.py release --output DIR` to build it from the current commit (it then has no QA evidence).
2. Run:

   ```
   python scripts/clean_account.py up --environment qa --account <number> --host <public name> \
     --release <folder> --academy-lab-role [--restore <backup folder>]
   ```

3. Review each plan and accept it (`--yes` accepts all of them). Plans that would delete the database, a disk, the network,
   the certificate or a registry are never applied.
4. The first time it stops with exit code 3 and prints the DNS records. Publish them and repeat the command.

It creates the state bucket, the secrets, the network, the registry and RDS; copies and checks the images; creates or
restores the databases and photos; starts Kafka, Elasticsearch and n8n; then Identity and its realm, the other services
and the web. It ends when the public addresses answer and a second plan shows no changes.

With `--restore`, `--release` must be the sealed release of the backup. Another one is refused before anything is created. A newer
release is installed afterwards.

To update an installation, run `up` with the new `--release`.

## Manual steps that remain

| Step | When | Why |
|---|---|---|
| Start the Academy lab and copy its credentials | Every session | Academy offers no other access |
| Check that the account has `LabRole` and `LabInstanceProfile`, and accept them with `--academy-lab-role` | New account | Academy does not allow creating roles. See section 13 of [qa-clean-rebuild.md](qa-clean-rebuild.md) |
| Publish the certificate records and the public name in the external DNS, unless the DNS token exists | New account | The DNS is outside AWS, and the load balancer has a new address in each account |
| Create `/huellamap/<environment>/reports-service/ecs/GROQ_API_KEY` as a SecureString and repeat `up` | Optional, new account | The key belongs to a third party. Without it, the photo analysis stays off |
| Keep the backup folder and its passphrase in different places | Every backup | Without the passphrase the backup is useless |
| Activate the events | New account | They are off until someone decides it |

## Events

After `up`, check each step before the next one:

```
python scripts/clean_account.py events --environment qa --account <number> --set search_consumer=on --set analytics_consumer=on
python scripts/clean_account.py events ... --set outbox=on
python scripts/clean_account.py events ... --set backfill=on      # then run the backfill API, and turn it off
python scripts/clean_account.py events ... --set n8n=on
```

Search and Analytics are not in the backup: the backfill fills them again from Reports.

## Backup

```
python scripts/clean_account.py backup --environment qa --account <number> --output <new folder outside the repository> [--start-database]
python scripts/clean_account.py verify --input <folder> [--rehearse]
```

`backup` never applies Terraform and never changes a service. With `--start-database` it starts a parked RDS and stops it at
the end, also after an error. If the computer stops in the middle, the next `backup` stops it.

| Data | Where the copy goes | How it comes back |
|---|---|---|
| Identity, Reports and n8n databases | RDS snapshot and encrypted dump | `up --restore`, which compares every row with the backup |
| Search and Analytics databases | RDS snapshot and encrypted dump | Same account: RDS snapshot. New account: rebuilt with the backfill. Their dumps are only a safety copy |
| Kafka, Elasticsearch and their private CA | Snapshot of the data volume | Same account: the volume. New account: certificates are issued again, and the data comes from the backfill |
| Photos | Encrypted files | `up --restore` |
| SSM parameters | Encrypted file | Same account: they stay. New account: only the n8n key, the Groq key and the DNS token are reused |
| Terraform state, progress file and sealed release manifest | Encrypted files | For analysis and recovery by hand. A state is never restored in another account |
| Public certificate | Only its description: AWS does not give the key | Same account: the same certificate. New account: requested and validated again |
| Images | Registry, and the candidate artifact that the sealed manifest names | `up --release`, which refuses any other content |

Checks: hashes calculated in the task and again on this computer, rows and content hash of every table, size and MD5 of each photo,
decryption of every file, and SHA-256 on the upload. `verify` repeats the offline part. `--rehearse` also restores the five
databases in a local container without network and compares them.

Copies: the output folder and `s3://huellamap-backups-<environment>-<account>/<time>/`, which survives a teardown. Every file is
encrypted with gpg (AES-256) before it leaves this computer. The passphrase is requested, or read from
`HUELLAMAP_BACKUP_PASSPHRASE`; it is never printed. An on-premise copy only needs that folder.

Retention: keep the newest three, `--keep N` to change it. Older copies are listed, and a person deletes them with their snapshots.
For an RPO of 24 hours, make one backup in every session.

Measured in QA on 2026-12-23 with a parked RDS: 22 minutes in total. About 8 were the start of RDS, 3 the dumps and snapshots,
9 the stop of RDS and 2 the photos, parameters and copies. The rehearsal compared 180 tables and 4951 rows with 0 mismatches in 14
seconds. A restore into a new RDS has not been measured yet.

`backup.json` says `"quiesced": false` when service tasks were running. That backup is valid for each database, but stop the
services first when the environment will be destroyed.

**Make it before the account ends.** An account that is already closed cannot be backed up.

A backup is only restored in a new installation, and never over existing data. The users keep their passwords. The
administrator passwords, the certificates and the other secrets are new in each account.

## Sealed release

When the account has an active release sealed by the workflows (`/huellamap/<environment>/app/releases/active`), `up` and `events`
always use its images. The progress file can be older, and `--release` is refused if its content is different.

## Automatic DNS

Create an HTTP token at <https://dynv6.com/keys/>, limited to the zone, and store it as the SecureString
`/huellamap/<environment>/dns/DYNV6_TOKEN`. `up` then publishes the public name and the certificate validation records, and waits
until they work. It only touches those CNAME records. Without the token it prints the records, as before.

This covers names in dynv6. A name in another DNS, such as the university one, needs its administrator once: a CNAME to the
dynv6 name, and the certificate validation record. Both stay valid when the load balancer changes.
