# Promote `dev` to `qa` after the separation of the states

This ends the [deployment freeze](hm-57-reconstruction-validation.md#deployment-freeze). Every step needs the owner. PROD does not take part.
Prepared on 2026-12-24. Only step 1 is done; everything after it is pending.

> **Changed by HM-58:** `dev` now has code of the services and the web, and a candidate for `qa` holds nine images. The approved candidate has four, so the
> five new ones and every changed one are built. The checks of 2026-12-24 below describe the earlier tree. See [the candidate of nine services](hm-58-selective-service-candidates.md).

## What was checked, without AWS

| Point | Result |
|---|---|
| Difference between `qa` and `dev` | CI, infrastructure and documentation. No service or web code |
| Approved candidate, run 49589065196 attempt 2 | Its checksum matches the variable. The four images would be reused today: neither the sources nor the base images changed. **Expires 2027-01-14** |
| History | `dev` contains the history of `qa` since #225, which changed no file |
| `QA_CLEAN_TFVARS_JSON` and `QA_ECS_BINDINGS` | The same in `qa` and `qa-terraform-apply`. The new delivery code accepts them |
| Environments | `qa` is complete. `qa-terraform-apply` allows self-review, which is the documented exception for one maintainer |
| AWS credentials in GitHub | From 2026-12-15: expired |
| End-to-End gate | **It would have failed**, see below |

**The End-to-End gate.** The integration test presses "Confirmar acceso", which the web shows when Analytics refuses a token without its own
audience. AWS configures that rule and the candidate environment did not, so there the button never appears. The candidate environment now uses
the same rule as the Terraform module, and a test keeps them equal. The gate is stricter than before.

Tried locally with the approved images and web: with the old rule Analytics answered 200 and there was no button; with the new one it answered 401,
the button appeared, and the dashboard loaded after pressing it. The complete gate runs in the pull request to `qa`.

## 1. Synchronize (done on 2026-12-24)

#223 and #225 are merged. If `qa` gets a new merge commit before the promotion, repeat #225: a pull request to `dev` that changes no file,
merged with **a merge commit**, because a squash loses the history that this is for.

## 2. Promote

1. Open the pull request from `dev` to `qa`. Eight checks are required, and four of them are the quality gates:

   | Gate | What it proves |
   |---|---|
   | Unit Tests | Services, realm, n8n, web and desktop |
   | Functional Tests | Services with real dependencies, contracts, identity and events between services |
   | Load Tests | Identity, Reports and Analytics on the candidate images |
   | End-to-End Tests | Reports, Search, Analytics and the web on the candidate images |

2. In "Build release candidate", confirm "reused approved image" for the four services. If one is built, stop: the release would not have the
   approved images.
3. The owner merges with a merge commit, because Deploy QA requires the exact tree that the gates tested. Nothing is deployed: the workflows are
   manual and stay disabled.

## 3. E2E credentials

Nobody has the passwords behind the six `QA_E2E_*` secrets, and GitHub does not show them. **Proposal:** point the secrets to the accounts
`hm57-e2e-a`, `-b` and `-org` created for HM-57. They passed the E2E tests after two reconstructions and are in the last backup. No password is reset and no user changes;
the previous accounts stay as they are.

1. With QA up, run the API and integration E2E from the computer with these accounts. Continue only if they pass.
2. The owner authorizes the change of the six secrets. In Git Bash:

   ```bash
   powershell -NoProfile -Command '$s = Get-Content "$env:USERPROFILE\.huellamap-backup\hm57-e2e-accounts.dpapi" | ConvertTo-SecureString; (New-Object Net.NetworkCredential("", $s)).Password' |
     tr -d '\r' | while IFS=$'\t' read -r label user password; do
       [[ "$label" =~ ^(USER_A|USER_B|ORG)$ && -n "$user" && -n "$password" ]] || { echo "Unexpected account file"; exit 1; }
       printf %s "$user" | gh secret set "QA_E2E_${label}_USERNAME" --env qa
       printf %s "$password" | gh secret set "QA_E2E_${label}_PASSWORD" --env qa
     done
   ```

   No value is printed or passed as an argument. It was tested with a simulated `gh`. The old values cannot be recovered afterwards.
3. Set `QA_LIVE_INTEGRATION_E2E` to `true` in `qa`. Without it Deploy QA skips Search, Analytics and the dashboard.

## 4. Seal a release, in a development session

1. `up` with the freeze active, then a stable capture.
2. Renew the credentials, which last as long as the session: `AWS_*` in `qa` with `refresh-aws-credentials.ps1 -Environment qa -AwsProfile
   <profile of the QA account> -FromProfile -Scope both`, and the three `QA_TF_APPLY_*` in `qa-terraform-apply`.
3. Compare the output of `clean_account.py inputs` with `QA_CLEAN_TFVARS_JSON`. If it changed, stop and review why.
4. `python scripts/qa-deployment-freeze.py off --apply`. It refuses if `qa` has the old code, and leaves Rollback disabled.
5. Deploy QA with `stage_only`, then QA ECS Terraform release with its run, attempt and checksum. The same images must give a plan without
   changes. Any other plan is a reason to stop.
6. Deploy QA without `stage_only`: load and E2E in AWS, and the seal.
7. `down` with at least 1 h 10 min left, even if something is unfinished. The seal can wait for another session.

If something fails after step 4, run `qa-deployment-freeze.py on --apply` and then `down`. The previous sealed release and the backups remain.

## 5. Real rollback, pending

The first compatible release was sealed on 2026-12-31. The plan of the test and its conditions are in [final acceptance](final-acceptance.md#session-4-second-release-and-real-rollback).

Rollback accepts only releases sealed with the current Terraform inputs. The active one is older and is refused, so **two** new sealed releases are
needed. This promotion gives the first. The second should contain a real change of a service: with identical images a rollback changes
nothing and proves little. Rollback is enabled only for that test.
