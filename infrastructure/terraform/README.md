# HuellaMap Terraform

Infrastructure as Code for the HuellaMap platform.

## Layout

```
infrastructure/terraform/
├── bootstrap/            HM-15 remote state bootstrap. Not managed by HM-16.
├── stacks/
│   └── platform/         Single root module. Identical for QA and Production.
├── environments/
│   ├── qa/               backend.hcl, env.tfvars, README.md
│   ├── prod/             backend.hcl.example, env.tfvars.example, README.md
│   └── shared/           Reserved for cross environment resources.
├── modules/
│   ├── networking/       VPC, subnets, internet gateway, route tables.
│   ├── security/         Load balancer, application and data security groups.
│   └── load-balancer/    Internet facing ALB, target groups and listeners.
└── deploy.ps1            Single execution entrypoint.
```

Three layers keep the environments isolated without duplicating code:

| Layer | Location | Changes per environment |
| --- | --- | --- |
| Code | `stacks/platform`, `modules/` | Never |
| Configuration | `environments/<env>/env.tfvars`, `backend.hcl` | Always |
| Secrets | Workstation or GitHub Actions secrets | Never versioned |

Initialization data is separated with `TF_DATA_DIR`, which `deploy.ps1` points to
`environments/<env>/.terraform`. The only shared Terraform artifact is
`stacks/platform/.terraform.lock.hcl`.

Terraform state never lives in the repository. Every environment stores its
state in its own S3 bucket:

| Environment | State location |
| --- | --- |
| QA | `s3://huellamap-tfstate-485209667102-us-east-1/qa/terraform.tfstate` |
| Production | `s3://huellamap-tfstate-911352156609-us-east-1/prod/terraform.tfstate` |

The local directories `environments/<env>/.terraform` and the ignored plan
files are the only local Terraform artifacts; they can be deleted and recreated
at any time without data loss.

## Prerequisites

- Terraform `>= 1.10.0`
- AWS CLI v2 with valid credentials
- PowerShell 5.1 or PowerShell 7

## Usage

All Terraform operations must go through `deploy.ps1`:

```powershell
cd infrastructure/terraform

./deploy.ps1 -Environment qa -Action fmt
./deploy.ps1 -Environment qa -Action init
./deploy.ps1 -Environment qa -Action validate
./deploy.ps1 -Environment qa -Action plan
./deploy.ps1 -Environment qa -Action apply
./deploy.ps1 -Environment qa -Action output -Json

# Local AWS profiles (AWS CLI and Terraform use the same credentials)
./deploy.ps1 -Environment qa -Action plan -AwsProfile huellamap-qa
./deploy.ps1 -Environment prod -Action plan -AwsProfile huellamap-prod
```

Without `-AwsProfile` the default AWS credential chain is used, which is how
GitHub Actions authenticates through environment credentials. With
`-AwsProfile` the script points both the AWS CLI (`--profile`) and Terraform
(`AWS_PROFILE`) at the same named profile, warns about conflicting AWS
environment variables, and restores every environment variable it touched
before exiting.

`apply` always generates a fresh plan first, so the applied configuration can
never be stale. The plan file is stored in
`environments/<env>/<env>.tfplan` and is ignored by git. `apply` then applies
exactly that saved plan file after verifying that it belongs to the selected
environment; a bare `terraform apply` is never executed.

`destroy` additionally requires `-ConfirmDestroy` and explicit authorization.
Destroying production requires `-ConfirmDestroy` **and** `-AllowProdDestroy`,
so a production destroy is blocked by default.

## Account validation

Every backend action performs three independent checks:

1. `deploy.ps1` compares `aws sts get-caller-identity` with `expected_account_id`.
2. `backend.hcl` declares `allowed_account_ids` for the S3 backend.
3. `guards.tf` fails the plan through a `terraform_data` precondition.

The wrapper also verifies that the state bucket, the variable file region and
the selected environment agree with each other before Terraform runs.

## AWS credential renewal

AWS Academy issues temporary credentials that expire when the lab ends. Two
independent local profiles keep QA and production isolated:

| Profile | Account | Used by |
| --- | --- | --- |
| `huellamap-qa` | `485209667102` | `./deploy.ps1 -Environment qa -AwsProfile huellamap-qa` |
| `huellamap-prod` | `911352156609` | `./deploy.ps1 -Environment prod -AwsProfile huellamap-prod` |

When the credentials expire, renew them in the AWS Academy lab and update the
matching profile on the workstation:

```powershell
aws configure --profile huellamap-qa     # paste the QA lab credentials
aws configure --profile huellamap-prod   # paste the production lab credentials

# Verify before running Terraform
aws sts get-caller-identity --profile huellamap-qa    # must return 485209667102
aws sts get-caller-identity --profile huellamap-prod  # must return 911352156609
```

Never print, copy or commit the credential values themselves; only the profile
names and account IDs appear in the repository.

GitHub Actions authenticates with environment credentials instead of profiles.
After each lab, refresh the repository secrets `AWS_ACCESS_KEY_ID`,
`AWS_SECRET_ACCESS_KEY` and `AWS_SESSION_TOKEN` (one set per environment,
ideally stored as GitHub Environment secrets for `qa` and `prod`). The workflow
calls `deploy.ps1` without `-AwsProfile`, so it keeps using the default
credential chain and is unaffected by local profile changes.

No other periodic authentication task is required.

## CI/CD

`.github/workflows/terraform.yml` provides:

- `pull_request` to `dev`, `qa` or `prod`: format check, `init -backend=false`
  and `validate`. No credentials are used.
- `workflow_dispatch`: manual `plan` or `apply` for a selected environment,
  protected by GitHub Environments named `qa` and `prod`.

Add required reviewers to those GitHub environments to gate every apply.

## Production onboarding

Production is shipped as templates only:

1. Run `bootstrap/bootstrap.ps1` inside the production account.
2. Copy `environments/prod/backend.hcl.example` to `backend.hcl` and replace
   `REPLACE_WITH_PROD_ACCOUNT_ID`.
3. Copy `environments/prod/env.tfvars.example` to `env.tfvars` and replace
   `REPLACE_WITH_PROD_ACCOUNT_ID`.
4. Run `deploy.ps1 -Environment prod -Action plan`.

Until the templates are completed, production actions fail fast.

## Documentation

- ADR: `docs/adr/0001-single-codebase-multi-environment-strategy.md`
- ADR: `docs/adr/0002-public-application-load-balancer.md`
- Stack inputs and outputs: `stacks/platform/README.md`
