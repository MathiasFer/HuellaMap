# Move QA to a new AWS Academy account

**Status: session 1 ran on 2026-12-30 and is accepted as an account migration. It is not an HM-57 cycle.** 167 tables and 66 photos came back without differences, and QA was destroyed
with a new verified backup, `20261231T024642Z`. Search and Analytics are still empty. Next: [session 2](qa-migration-session-2.md). QA moves from 612504579039 to **190932707962**, both in us-east-1. The new account starts with USD 50. The previous account and its backups stay untouched until the
restoration is verified. The commands are explained in [account-replacement.md](account-replacement.md) and [ephemeral-qa.md](ephemeral-qa.md).

## What is reused

- The stacks `clean-persistent` and `clean-platform`, with one state each. No module changes.
- One RDS instance for every PostgreSQL service, each with its own database and role. Deduplication stays in Supabase.
- The five new services come from the nine-service candidate (HM-58).

A state is never copied between accounts, and an RDS or volume snapshot is not shared. The data travels in the encrypted dumps and photos.

## What depends on the account

| Item | In the new account | Who |
|---|---|---|
| Account number | `qa.account_id` in `targets.json`, and the expected value in `tests/cicd/test-deployment-target.py` | Done in #264 |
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
| Nine-service candidate | Run 52867503006 attempt 1, in `qa` since #263: the four gates passed on the final tree, with the nine images of run 52856815592 |

### 180 tables or 167

Both numbers are correct for backup `20261225T002245Z`.

| Databases | Tables | Rows | Compared by |
|---|---:|---:|---|
| Keycloak 101, n8n 55, Reports 11 | 167 | 5013 | `up --restore` in the new account |
| Search 8, Analytics 5 | 13 | 613 | Only by `verify --rehearse`. In a new account they start empty and the backfill fills them from Reports |
| The five databases | 180 | 5626 | `verify --rehearse`, and `up` from a snapshot in the same account |

The dumps of Search and Analytics stay in the backup. After the backfill, compare the number of reports, not their rows.

### Reports with the new version

Rehearsed on 2026-12-30 with the real dump, in a local PostgreSQL without network. The migrations of the sealed image validated version 8, and the ones of the
nine-service candidate took it to version 11. The 11 tables and 2639 rows kept their content; only the new column `parked_at` was added to `outbox_event`.
The other services were not rehearsed this way.

### Provenance of the web image

The sealed image `sha256:9f49fe38...` is only in the registry of the previous account: the candidate holds the bundle, not the image. A new build has other
file times, and therefore another digest. **It is not the sealed image, and nothing may present it as such.** What is proved offline:

| Check | Result |
|---|---|
| SHA-256 of the preserved bundle against the sealed manifest | Identical |
| Sealed tag `release-3f50760c...`, which is a hash of the bundle, the Dockerfile and the nginx template | Calculated again from the bundle and `b6d3662`: identical |
| Log of the staging run 49596275310 | Contains the sealed digest. That workflow compares the content of the pushed image before writing the manifest |
| `packaged_web_matches` of Deploy QA on the rebuilt image, with the files of `b6d3662` | Same bundle and template. Another template was refused |
| Base layers | The 8 layers of the pinned nginx |

The new account does not need the old digest. `up --restore` compares the content of the four services and the SHA-256 of the web bundle with the seal, and
builds the web from that bundle. The new digest is recorded, and Deploy QA later seals the images of the new account.

**One difference is intended:** `up` uses the nginx template of the current code, which also routes Map and Organization. So the first web of the new account
has the sealed bundle and a newer proxy configuration. To keep the exact old image, pull it by digest from the previous account. That needs AWS access and
its own approval, and must happen before that account is closed.

## Before the first session

1. Make a second copy of the backup folder and of the sealed candidate on another disk. Keep the passphrase apart. The S3 copy of the previous account
   disappears if that account is closed.
2. Rehearse the backup without AWS: `python scripts/clean_account.py verify --input <backup> --rehearse`. It asks for the passphrase.
3. Set the repository variables `QA_APPROVED_CANDIDATE_RUN`, `_ATTEMPT` and `_SHA256` to the nine-service candidate, after its review. Then the next run
   reuses its nine images. Without this it builds them again, with other digests.
4. `targets.json` changes the tree, so the four gates run again on the promotion. Merge the promotion only after that.
5. Save the credentials of the new account under a **new** local AWS profile. Do not overwrite the one of the previous account.
6. Keep the deployment workflows frozen.

## Session 1: restore and verify

The checklist and the commands are in [qa-migration-session-1.md](qa-migration-session-1.md): `up --restore` with the sealed release, comparison of 167 tables and 66
photos, a known report, and `down` with the first verified backup of the new account. The events stay off.

**Only now the restoration is verified.** The owner decides then what happens to the previous account. No command here deletes anything in it.

## Session 2: the nine services

The commands, the secrets, the GitHub values and the estimates are in [qa-migration-session-2.md](qa-migration-session-2.md). It needs two lab sessions.

1. With QA down: `integration --set map=on --set organization=on --set scraper=on --set enrichment=on --set deduplication=on --scraper-start <date>`,
   without a schedule. Store the parameters of the table.
2. `up --release <nine-service candidate>`. The account has no sealed release yet, so it accepts the new candidate.
3. Park the held events of the demo seed, turn on the events and run the backfill once, with a new job number. It fills Search, Analytics and Map. The endpoint is private, so it needs a tunnel and a
   temporary network rule.
4. Set the GitHub values, lift the freeze and follow [qa-promotion.md](qa-promotion.md) to seal the release. Automatic publication stays off.
5. `down`.

A real rollback needs two sealed releases with nine services, so it comes later.

## If something fails

| Moment | Action |
|---|---|
| `up` is interrupted | Repeat the same command. It continues |
| The rows differ | No service has started. Keep the output and stop. The backup is not changed |
| The new account does not work | Run `down` or `contain` in it. The previous environment is rebuilt with its own profile, from commit `9f97e28`, whose `targets.json` has that account: that `up` also returns the DNS |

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

- The nine services in AWS, and the projections after the backfill.
- The real Supabase project and the scraper session.
