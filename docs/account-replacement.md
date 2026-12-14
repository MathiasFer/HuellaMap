# Building and replacing an AWS account

AWS Academy accounts are temporary. QA or PROD can be rebuilt in a new one with the same code, the same images and one
command, `scripts/clean_account.py`. Nothing in Git changes: the account number, the public name and the backup are
arguments, and everything else is calculated from them or read from AWS.

Tested offline with simulated accounts and an empty state. **Not yet tested in a real new account.**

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

To update an installation, run `up` with the new `--release`.

## Manual steps that remain

| Step | When | Why |
|---|---|---|
| Start the Academy lab and copy its credentials | Every session | Academy offers no other access |
| Check that the account has `LabRole` and `LabInstanceProfile`, and accept them with `--academy-lab-role` | New account | Academy does not allow creating roles. See section 13 of [qa-clean-rebuild.md](qa-clean-rebuild.md) |
| Publish the certificate records and the public name in the external DNS | New account | The DNS is outside AWS, and the load balancer has a new address in each account |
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
python scripts/clean_account.py backup --environment qa --account <number> --output <new folder outside the repository>
```

It saves the Identity, Reports and n8n databases, the photos and the n8n key. Each file is encrypted with gpg (AES-256) and
read back to check it. The passphrase is requested, or read from `HUELLAMAP_BACKUP_PASSPHRASE`; it is never printed. The
copies in AWS are deleted at the end. The backup does not depend on the account, and the QA backup of 2026-12-14 has
the same format.

**Make it before the account ends.** An account that is already closed cannot be backed up.

A backup is only restored in a new installation, and never over existing data. The users keep their passwords. The
administrator passwords, the certificates and the other secrets are new in each account.
