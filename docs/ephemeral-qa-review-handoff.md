# Independent review of the ephemeral QA lifecycle (HM-50, HM-51, HM-55, HM-57)

For the independent technical reviewer, with any tool, as long as the reviewer did not implement the work. The implementer wrote this
document, so treat each statement as a claim to verify. **The review is pending and nothing here is a sign-off.**

## Rules

- Read only. Do not access AWS, run a deployment, change GitHub settings, merge or close issues. Do not run `up`, `down`, `split`, `backup`
  or `contain`. QA stays destroyed, the workflows frozen and PROD untouched.
- Do not open the backups or print secrets. The captures contain fingerprints, never values.
- Report a criterion without evidence as not verified, also if the issue is closed.

## Scope

| Issue | State | Pull requests | Merge commits |
|---|---|---|---|
| HM-50 (#188) | Closed | #217 | `fdbd257` |
| HM-51 (#189) | Closed | #218 | `680e5ac` |
| HM-55 (#193) | Closed | #219 | `2ff30af` |
| HM-57 (#195) | Open | #220, #221, #222, #223 | `627f05d`, `37d99bc`, `a88b88f`, `ad76a7d` |

Code: `scripts/clean_account.py`, `disposable.py`, `academy_session.py`, `validate_reconstruction.py`, `qa-deployment-freeze.py`, `dynv6.py`;
`infrastructure/database-bootstrap/`, `infrastructure/realm/`; the stacks `clean-persistent` and `clean-platform`.

Documents: [operation](ephemeral-qa.md), [results](hm-57-reconstruction-validation.md), [final report](hm-57-final-report.md),
[revised criteria](hm-57-acceptance-criteria.md), [promotion](qa-promotion.md).

## Claims to verify

"Local" means simulated AWS or local containers. "AWS" means executed on 2026-12-24.

| Issue | Criterion | Claim | Where to look |
|---|---|---|---|
| HM-50 | Verified backup of each persistent store, with counts and checksums | AWS, 4 teardowns | `backup.json` of each backup, logs `down-*` |
| HM-50 | Restore with 0 mismatches | AWS in `up` 1 and 3. **`up` 2 had one difference, accepted once** | Incident in the results |
| HM-50 | Restore in 30 minutes or less | RDS and row comparison: 14 to 15 minutes. The whole `up` is longer. Decide which one the criterion means | Table of stages |
| HM-50 | RPO of 24 hours | By design a backup precedes each teardown. **Nothing schedules one while QA is up** | `clean_account.py` |
| HM-50 | University hostname after recreation | **Not validated**, although the issue is closed. Tracked in #224 | |
| HM-50 | Encrypted, not public, no secrets in logs | Local and AWS | Tests, logs |
| HM-51 | One command rebuilds QA in 15 to 30 minutes | **Not met**: 37 to 40 minutes. The issue is closed; the target was revised later in #195 | Final report |
| HM-51 | Teardown in 30 minutes or less, refused without a verified backup | Time met in 2 of 4. Refusal: local | `test_nothing_is_destroyed_without_a_verified_backup` |
| HM-51 | Persistent resources are never destroyed | AWS, 4 teardowns; local negative tests | Captures, `disposable.py` |
| HM-51 | An older release is rejected | Local | `test_the_sealed_release_is_never_replaced_by_an_older_one` |
| HM-55 | Short time: backup first and no long operation | Local. In AWS only `ready --minutes 230` was refused | `test_a_short_teardown_makes_the_backup_first_and_does_not_destroy` |
| HM-55 | Failed verification blocks and alerts | Local. **The webhook alert is optional and was not tried with a real receiver** | `test_a_failed_verification_blocks_and_alerts` |
| HM-55 | Interrupted teardown, demonstrated once | **Local only**, not in AWS | `test_every_interruption_of_a_cycle_can_be_resumed_*` |
| HM-57 | Two consecutive cycles in the target | **Not met**, 0 of 2 under the revised criteria | Final report |
| HM-57 | Sealed digests after each cycle | AWS, 3 reconstructions | Captures |
| HM-57 | Load balancers after `up` 3 | **Unresolved**, not passed | `capture-up-3.json` |
| HM-57 | Bastion | **Not validated**, moved to HM-56 (#194) | |
| HM-57 | Real rollback | **Not validated** | [Promotion](qa-promotion.md) |

## Points that deserve a second opinion

1. The shutdown race (`fe950f5`): can anything still write between the check of the tasks, the dumps and the snapshots? Consider the hosts,
   n8n, the storage broker and S3 uploads.
2. The one-time exception of `up` 2 ran outside the repository. Its script is not published; its log is `up-2`. Is the documented scope enough?
3. The backup of `down` 2 was made with the race. Should it be kept as a valid restore point?
4. The capture now waits up to 8 minutes for draining tasks. Can that hide a real failure?
5. The summary prints 17.3 minutes and "met" for `up` 1, because the tool did not add failed attempts yet. The report uses 42 and "not met".
6. The rules for closing HM-50, HM-51 and HM-55 with criteria that were pending.

## Reproduce without AWS

From the root of the repository, with Python 3.12 and Docker for the third command:

```
python tests/cicd/test-clean-account.py
python tests/cicd/test-validate-reconstruction.py
bash tests/cicd/test-database-bootstrap.sh
python tests/cicd/test-qa-deployment-freeze.py
python tests/cicd/test-qa-build-reuse.py
```

One test of the first command is skipped without an initialized Terraform stack; the Terraform check of each pull request runs it.

The evidence is on the computer of the owner, outside the repository: `C:\Projects\HuellaMap-hm57-captures`. The final report has the
beginning of each SHA-256.

```
python scripts/validate_reconstruction.py summary C:\Projects\HuellaMap-hm57-captures
python scripts/validate_reconstruction.py compare C:\Projects\HuellaMap-hm57-captures\capture-start.json C:\Projects\HuellaMap-hm57-captures\capture-down-4.json
```

## Expected result

A comment in #195 with: the commit reviewed, commands run and their results, one line per claim (confirmed, refuted or not verified),
findings by severity, and a decision: sign-off, sign-off with conditions, or rejected. **A sign-off cannot declare the lifecycle operational while
the two cycles are pending.**
