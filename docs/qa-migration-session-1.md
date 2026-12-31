# Session 1 in account 190932707962: preflight and commands

**This ran on 2026-12-30.** The findings and their corrections are in [session 2](qa-migration-session-2.md#what-session-1-left). The context is in
[qa-account-migration.md](qa-account-migration.md). All commands are for one PowerShell window, which stays open.

Goal: restore the backup `20261225T002245Z` with the sealed release of four services, compare it, and destroy QA with a new verified backup.
The events stay off and the nine services are not installed.

## 1. Preflight without AWS

```powershell
$repo    = 'C:\Projects\HuellaMap\.claude\worktrees\qa-session'
$release = 'C:\Backups\HuellaMap\qa\sealed-release-qa-b6d3662564fd-49600693576-1\sealed-candidate'
$backup  = 'C:\Projects\HuellaMap-hm57-backups\20261225T002245Z'
$output  = 'C:\Projects\HuellaMap-qa-190932707962'
$account = '190932707962'
$qa      = @('--environment', 'qa', '--account', $account)
Set-Location $repo

git rev-parse 'HEAD^{tree}'                              # a7e04c8e2e6a5e7ea8e596d2c2e3c1d581e4d57e
git status --short                                       # empty
python scripts\deployment_target.py qa                   # EXPECTED_ACCOUNT_ID=190932707962
python scripts\qa-deployment-freeze.py status            # FROZEN
python scripts\candidate-evidence.py verify-archives $release
(Get-FileHash "$release\candidate.json").Hash            # E23CC318AE326EF960DFE0C6F7636BB8BC766522D4097CB6E4A9AC488FFAE2C6
docker info --format '{{.ServerVersion}}'
gh auth status
```

- [ ] Every value is the expected one.
- [ ] The backup and the sealed candidate have a second copy on another disk.
- [ ] Docker and the internet connection work, and drive C has 10 GB free. The images to upload are about 0.7 GB.
- [ ] Nobody else uses QA, and the previous environment stays destroyed.

## 2. Passphrase and credentials, never on the screen

```powershell
$secure = Get-Content "$env:USERPROFILE\.huellamap-backup\passphrase.dpapi" | ConvertTo-SecureString
$env:HUELLAMAP_BACKUP_PASSPHRASE = (New-Object Net.NetworkCredential('', $secure)).Password
python scripts\clean_account.py verify --input $backup   # 145 encrypted files verified

Remove-Item Env:AWS_ACCESS_KEY_ID, Env:AWS_SECRET_ACCESS_KEY, Env:AWS_SESSION_TOKEN -ErrorAction SilentlyContinue
```

- [ ] The lab of the **new** account is started. The page shows 0 of 50 USD and at least 3 h 30 min.

## 3. Credentials and read-only checks. Needs authorization

The profile is new. The profile `huellamap-qa-new` of the previous account is not changed.

```powershell
.\scripts\refresh-aws-credentials.ps1 -Environment qa -Scope local -AwsProfile huellamap-qa-190932707962
$env:AWS_PROFILE = 'huellamap-qa-190932707962'
$env:AWS_REGION  = 'us-east-1'

aws sts get-caller-identity --query Account --output text
aws iam get-role --role-name LabRole --query Role.Arn --output text
aws iam get-instance-profile --instance-profile-name LabInstanceProfile --query InstanceProfile.Arn --output text
aws s3api list-buckets --query 'Buckets[].Name' --output text
aws rds describe-db-instances --query 'DBInstances[].DBInstanceIdentifier' --output text
aws ec2 describe-vpcs --query 'Vpcs[].[VpcId,IsDefault]' --output text
aws ec2 describe-instance-type-offerings --filters 'Name=instance-type,Values=t3.medium,t3.large,t3.xlarge' --query 'InstanceTypeOfferings[].InstanceType' --output text
aws rds describe-orderable-db-instance-options --engine postgres --engine-version 16.16 --db-instance-class db.t4g.micro --query 'length(OrderableDBInstanceOptions)'
aws service-quotas get-service-quota --service-code ec2 --quota-code L-1216C47A --query Quota.Value
```

`-Scope local` does not touch GitHub. The script asks for the three values, hides them, and refuses another account.

**Go** only if all of this is true:

- [ ] The account is 190932707962, and both roles exist.
- [ ] No bucket, database or network of HuellaMap exists. Only the default network.
- [ ] The three instance types appear, the database option is more than 0, and the quota is at least 6 vCPU (10 for the nine services with t3.xlarge).

A denied quota query is not a reason to stop. Any other difference is.

## 4. Restore

```powershell
python scripts\clean_account.py session @qa --remaining 03:50        # the time of the lab page
python scripts\clean_account.py up @qa --host qa.huellamap.dynv6.net --release $release --restore $backup --academy-lab-role
```

In a second window, from `$repo`: `python scripts\clean_account.py session --environment qa --account 190932707962 --watch`.

- Read each plan before accepting it. In an empty account a plan may only create resources. **Stop if one changes or deletes anything unexpected.**
- `up` changes the public name to the new account, with the DNS token of the backup.
- Expect about one hour. Reconstructions took 40 minutes, and here the images are also uploaded and the dumps restored.
- After an interruption or exit code 3, repeat the same `up`.

Required results:

- [ ] `Restored data verified: 167 tables, 0 mismatches`
- [ ] `Photos restored: 66`
- [ ] `The services use the approved image digests`
- [ ] `A second plan shows no changes`

If the rows differ, no service has started. Keep the output and stop.

## 5. Verify

```powershell
python scripts\validate_reconstruction.py capture --account $account --label restored --output "$output\captures" --balance 50

$secure = Get-Content "$env:USERPROFILE\.huellamap-backup\hm57-e2e-accounts.dpapi" | ConvertTo-SecureString
foreach ($line in (New-Object Net.NetworkCredential('', $secure)).Password -split "`r?`n") {
    $label, $user, $password = $line -split "`t"
    if ($label -eq 'USER_A') { $env:QA_E2E_USER_A_USERNAME = $user; $env:QA_E2E_USER_A_PASSWORD = $password }
}
Remove-Variable secure, line, label, user, password
python scripts\validate_reconstruction.py report check --file C:\Projects\HuellaMap-hm57-captures\report.json
```

The first command needs the real balance of the page. The last one signs in with the E2E account of HM-57 and checks that the
report and the photo of the previous account are identical. That report is valid until 2027-01-23. Do not add `--search`: Search is empty in this session.

- [ ] Every line of the capture says PASS. A failed check is written down, not repeated until it passes.
- [ ] The report and the bytes of its photo are the same.
- [ ] A known person signs in with their usual password.

## 6. Destroy with a verified backup

Start it with at least 1 h 20 min left, even if block 5 is unfinished.

```powershell
python scripts\clean_account.py down @qa --output "$output\backups"
python scripts\clean_account.py status @qa
Remove-Item Env:HUELLAMAP_BACKUP_PASSPHRASE, Env:AWS_PROFILE, Env:QA_E2E_USER_A_USERNAME, Env:QA_E2E_USER_A_PASSWORD
```

- [ ] The backup was rehearsed with 0 mismatches, and `Persistent resources verified` appears.
- [ ] Copy the new backup to the second disk, and write down the balance.

If the time runs out: `python scripts\clean_account.py contain @qa`.

## The web of this session

It is built from the sealed bundle, whose SHA-256 is compared before anything is created, with the current proxy configuration. Rehearsed without AWS on 2026-12-30: the
content check of Deploy QA passes. **It is not the sealed image**: the digest `sha256:9f49fe38...` exists only in the registry of the previous account.

## What this session does not do

- No events, backfill, new services, GitHub values or sealed release.
- **Search and Analytics stay empty until session 2.** The backfill has no public route: it needs a private tunnel and a temporary network rule. One run in session 2
  fills Search, Analytics and Map. Use a **new job number**: the previous ones come back with the database as finished, and would send nothing.
- Nothing in the previous account. Its resources, credentials and backups stay until the owner accepts the restoration.
