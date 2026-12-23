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
│   ├── load-balancer/    Internet facing ALB, target groups and listeners.
│   ├── ecr/              Private container registries for the three services.
│   └── compute/          Launch template, Auto Scaling Group and CPU scaling.
└── deploy.ps1            Single execution entrypoint.
```

The current QA uses two other stacks, managed by `scripts/clean_account.py` instead of `deploy.ps1`: `stacks/clean-persistent`
(network, registry, certificate and data volume) and `stacks/clean-platform` (everything that is destroyed between sessions).
See [ephemeral QA](../../docs/ephemeral-qa.md).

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

## Container registry (ECR)

HM-19 adds `modules/ecr`, provisioned identically in both accounts through
`stacks/platform`:

| Repository | Image |
| --- | --- |
| `huellamap/identity-service` | Customized Keycloak |
| `huellamap/reports-service` | Java 21, Spring Boot, PostgreSQL/PostGIS, Kafka, transactional outbox |
| `huellamap/search-service` | Java 21, Spring Boot, Elasticsearch, Kafka |

Repositories are private, use immutable tags, AES256 encryption at rest,
`force_delete = false`, scan on push (repository level plus one account wide
BASIC wildcard rule) and a lifecycle policy that expires untagged images
after 14 days while never touching tagged release images. Design decisions
are documented in `docs/adr/0004-amazon-ecr-container-registry.md`.

### Image tagging

- Primary tag: the full Git commit SHA of the build (for example
  `a84574b1f2c3...`), unique, immutable and traceable to the source.
- `latest` is never used as a deployment tag.
- Optional immutable release tags follow `vX.Y.Z`.

### Promotion from QA to production

QA and production are separate accounts with separate registries. The same
artifact is promoted by digest, without rebuilding:

```powershell
$sha   = git rev-parse HEAD
$repo  = "huellamap/identity-service"
$qaReg = "485209667102.dkr.ecr.us-east-1.amazonaws.com"
$prReg = "911352156609.dkr.ecr.us-east-1.amazonaws.com"

# Authenticate both registries
aws ecr get-login-password --profile huellamap-qa   | docker login --username AWS --password-stdin $qaReg
aws ecr get-login-password --profile huellamap-prod | docker login --username AWS --password-stdin $prReg

# Resolve the QA digest for the SHA tag
$digest = aws ecr describe-images --profile huellamap-qa --repository-name $repo `
  --image-ids imageTag=$sha --query 'imageDetails[0].imageDigest' --output text

# Pull by digest from QA, push the identical manifest to production
docker pull "$qaReg/$repo@$digest"
docker tag  "$qaReg/$repo@$digest" "$prReg/$repo:$sha"
docker push "$prReg/$repo:$sha"

# Both digests must be identical
aws ecr describe-images --profile huellamap-prod --repository-name $repo `
  --image-ids imageTag=$sha --query 'imageDetails[0].imageDigest' --output text
```

### IAM permissions

CI/CD publishing needs the following policy on the future GitHub Actions
identity (one per account, replace the account ID). No IAM object is created
by HM-19:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "EcrAuth",
      "Effect": "Allow",
      "Action": "ecr:GetAuthorizationToken",
      "Resource": "*"
    },
    {
      "Sid": "EcrPublish",
      "Effect": "Allow",
      "Action": [
        "ecr:BatchCheckLayerAvailability",
        "ecr:GetDownloadUrlForLayer",
        "ecr:BatchGetImage",
        "ecr:PutImage",
        "ecr:InitiateLayerUpload",
        "ecr:UploadLayerPart",
        "ecr:CompleteLayerUpload",
        "ecr:DescribeImages",
        "ecr:DescribeRepositories"
      ],
      "Resource": "arn:aws:ecr:us-east-1:REPLACE_WITH_ACCOUNT_ID:repository/huellamap/*"
    }
  ]
}
```

EC2 pulling needs no new IAM: `LabInstanceProfile` already points at
`LabRole`, and `LabRole` in both accounts already has
`AmazonEC2ContainerRegistryReadOnly` attached.

### Registry verification

```powershell
aws ecr describe-repositories --profile huellamap-qa `
  --query 'repositories[].{name:repositoryName,url:repositoryUrl}' --output table
aws ecr get-lifecycle-policy --profile huellamap-qa --repository-name huellamap/identity-service
aws ecr get-registry-scanning-configuration --profile huellamap-qa

# After the first image push
aws ecr describe-images --profile huellamap-qa --repository-name huellamap/identity-service `
  --query 'imageDetails[].{tags:imageTags,digest:imageDigest}' --output table
```

A future `huellamap/gateway-service` repository is added by inserting one
key into `ecr_repositories`; it is not created in HM-19.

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
- ADR: `docs/adr/0003-production-account-onboarding.md`
- ADR: `docs/adr/0004-amazon-ecr-container-registry.md`
- ADR: `docs/adr/0005-ec2-auto-scaling-compute.md`
- ADR: `docs/adr/0006-persistent-data-infrastructure.md`
- ADR: `docs/adr/0007-automated-cicd-pipelines.md`
- ADR: `docs/adr/0008-n8n-automation-integration.md`
- ADR: `docs/adr/0009-ecs-service-scaling-and-api-gateway.md`
- Stack inputs and outputs: `stacks/platform/README.md`
