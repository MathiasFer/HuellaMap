# Move QA to a new AWS Academy account

**Status: prepared offline. Nothing ran in AWS.** The new account starts with USD 50. The previous account and its backups stay untouched until the
restoration is verified. The commands are explained in [account-replacement.md](account-replacement.md) and [ephemeral-qa.md](ephemeral-qa.md).

## What is reused

- The stacks `clean-persistent` and `clean-platform`, with one state each. No module changes.
- One RDS instance for every PostgreSQL service, each with its own database and role. Deduplication stays in Supabase.
- The five new services come from the nine-service candidate (HM-58).

A state is never copied between accounts, and an RDS or volume snapshot is not shared. The data travels in the encrypted dumps and photos.

## What depends on the account

| Item | In the new account | Who |
|---|---|---|
| Account number | `qa.account_id` in `targets.json`, and the expected value in `tests/cicd/test-deployment-target.py` | Pull request |
| Terraform backend | Bucket `huellamap-tfstate-<account>-us-east-1`. The keys are the same | `up` |
| S3 for photos and backups | `huellamap-photos-qa-<account>`, `huellamap-backups-qa-<account>` | `up`, `down` |
| ECR | New and empty. The images are copied from the candidate and compared with their approved content | `up` |
| IAM | `LabRole` and `LabInstanceProfile` must exist. Nothing is created | `up` checks it |
| RDS, network, load balancers, hosts | New | `up` |
| ACM certificate | New, with its own validation record | `up` |
| Private certificates of Kafka, Elasticsearch and the broker | New | Hosts |
| Public DNS | `qa.huellamap.dynv6.net` stays, so the web and the issuer do not change. It points to the new load balancer | `up`, with the token of the backup |
| n8n key, Groq key, DNS token | Copied from the backup | `up --restore` |
| Other generated passwords | New | `up` |
| `scraper/session`, `scraper/sources`, `deduplication/url`, `deduplication/migration-url`, `deduplication/database-ca-pem` | Never were in a backup. SecureString under `/huellamap/qa/` | Owner |
| `enrichment/groq-api-key` | Optional | Owner |
| Release history | Empty. The manifests of the previous account name that account and are refused | Deploy QA seals the first one |
| GitHub `qa` | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN` | Owner, every session |
| GitHub `qa-terraform-apply` | The three `QA_TF_APPLY_*` | Owner, every session |
| `QA_CLEAN_TFVARS_JSON`, in both | The output of `inputs` | Owner |
| `QA_ECS_BINDINGS`, in both | Names, without an account number. Add the five new services | Owner |
| `QA_E2E_*` | The users come back with the database. See [qa-promotion.md](qa-promotion.md) | Owner |

These do not change: the plan keys, `PROJECTION_RDS_CA_SHA256`, and `platform` with its `env.tfvars` and scripts of the
first account (485209667102), which the clean stack does not use.

## Two releases, in this order

The backup belongs to `qa-b6d3662564fd-49600693576-1`, which has four services. `up --restore` accepts only that content. The data is therefore
verified with a known release, and the nine services come later. A test simulates the whole order with two accounts.

| Material | State on 2026-12-30 |
|---|---|
| Backup `20261225T002245Z` (last one, services stopped) | On the computer of the owner. 145 files with correct hashes. Not decrypted in this check |
| Sealed candidate, run 49589065196 attempt 2 | Verified on the same computer. **The GitHub artifact expires on 2027-01-14** |
| Nine-service candidate | Run 52856815592 attempt 1: the four gates passed on `9f97e28`, before the change of `targets.json` |

## Before the first session

1. Make a second copy of the backup folder and of the sealed candidate on another disk. Keep the passphrase apart. The S3 copy of the previous account
   disappears if that account is closed.
2. Rehearse the backup without AWS: `python scripts/clean_account.py verify --input <backup> --rehearse`. It asks for the passphrase.
3. Set the repository variables `QA_APPROVED_CANDIDATE_RUN`, `_ATTEMPT` and `_SHA256` to the nine-service candidate, after its review. Then the next run
   reuses its nine images. Without this it builds them again, with other digests.
4. Change `targets.json` and its test in a pull request to `dev`. It changes the tree, so the four gates run again on the promotion. Merge the
   promotion only after that.
5. Save the credentials of the new account under a **new** local AWS profile. Do not overwrite the one of the previous account.
6. Keep the deployment workflows frozen.

## Session 1: restore and verify

1. `session --remaining <HH:MM>`, then:

   ```
   python scripts/clean_account.py up --environment qa --account <new> --host qa.huellamap.dynv6.net \
     --release <sealed candidate> --restore <backup> --academy-lab-role
   ```

   It creates everything, restores the dumps, and compares every table of Identity, Reports and n8n before a service starts.
2. Expected for that backup: 167 tables (101 Keycloak, 11 Reports, 55 n8n) with 0 mismatches, and 66 photos. Then turn on the events and run the backfill, which fills Search and Analytics again.
3. Check a known user, a known report with its photo, Search and Analytics.
4. `down`. It makes the first verified backup of the new account.

**Only now the restoration is verified.** The owner decides then what happens to the previous account. No command here deletes anything in it.

## Session 2: the nine services

1. With QA down: `integration --set map=on --set organization=on --set scraper=on --set enrichment=on --set deduplication=on --scraper-start <date>`,
   without a schedule. Store the parameters of the table.
2. `up --release <nine-service candidate>`. The account has no sealed release yet, so it accepts the new candidate.
3. Set the GitHub values, lift the freeze and follow [qa-promotion.md](qa-promotion.md) to seal the release. Automatic publication stays off.
4. `down`.

A real rollback needs two sealed releases with nine services, so it comes later.

## If something fails

| Moment | Action |
|---|---|
| `up` is interrupted | Repeat the same command. It continues |
| The rows differ | No service has started. Keep the output and stop. The backup is not changed |
| The new account does not work | Run `down` or `contain` in it. The previous environment is rebuilt with its own profile, from a checkout with its `targets.json`: that `up` also returns the DNS |

The previous account can only help while it has balance: a rebuild costs between USD 1.1 and 1.8, and its stored data about 0.30 per day. Read its balance
first. Never run `up` in both accounts: they share the public name.

## Cost in the new account

| Part | USD |
|---|---:|
| Session 1, four services, about three hours | 1.10 to 1.80 |
| Session 2, everything, four hours | 2.50 to 2.90 |
| Each day with QA down | 0.30 |

These are estimates ([source](hm-68-qa-integration.md)). The USD 50 allow about twelve complete sessions in a month, with the daily cost and the reserve of 1.50.

## Not verified

- `up --restore` in a real new account, and how long it takes.
- The limits of the new account: instance types, quotas and `LabRole`.
- The real Supabase project and the scraper session.
