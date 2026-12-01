# ADR 0003: Production Account Onboarding

- Status: Accepted
- Date: 2026-11-29
- Ticket: HM-18
- Related: HM-15 (bootstrap and remote state), HM-16 (networking and security),
  HM-17 (application load balancer), ADR 0001 (single codebase), ADR 0002
  (public application load balancer)

## Context

QA runs in AWS Academy account `485209667102` with a completed bootstrap, the
networking and security foundation and a public Application Load Balancer that
answers HTTP 200. Production lives in a second AWS Academy account,
`911352156609`, with no state bucket and no resources yet.

HM-18 must provision production by reusing the existing Terraform code without
duplicating it, without touching QA resources, QA remote state or QA
configuration, and without storing any credential in the repository. AWS Academy
issues temporary credentials per account, so local runs need a way to select
the right account explicitly while GitHub Actions keeps authenticating through
environment credentials.

## Decision

1. **Independent account, bucket and state key.**
   Production uses `s3://huellamap-tfstate-911352156609-us-east-1` with the key
   `prod/terraform.tfstate`. QA keeps
   `s3://huellamap-tfstate-485209667102-us-east-1/qa/terraform.tfstate`,
   verified unchanged during HM-18. The two accounts share no state, no bucket
   and no lock.

2. **Zero code duplication.**
   `stacks/platform` and `modules/*` are identical for both environments. The
   only production specific files are `environments/prod/backend.hcl` and
   `environments/prod/env.tfvars`, which carry the account ID, the
   `10.20.0.0/16` VPC CIDR and the production tags.

3. **Profile based local authentication.**
   `deploy.ps1` accepts an optional `-AwsProfile` parameter. When present, the
   AWS CLI receives `--profile` and Terraform receives `AWS_PROFILE`, so both
   tools resolve the same credentials. Conflicting AWS environment variables
   are detected, reported, ignored for the run and restored in the `finally`
   block together with `AWS_REGION` and `TF_DATA_DIR`. Without the parameter
   the script behaves exactly as before, which keeps the GitHub Actions
   workflow (environment credentials) unchanged.

4. **Parametrized bootstrap with an explicit account assertion.**
   `bootstrap.ps1` accepts `-Profile`, `-ExpectedAccountId` and `-BackendFile`.
   Defaults reproduce the previous behaviour byte for byte. The production run
   writes `backend.prod.local.hcl` (gitignored), so the QA
   `backend.local.hcl` and the QA bootstrap state are never modified.
   `-ExpectedAccountId` aborts before any bucket operation when the profile
   belongs to another account. Bucket versioning, public access blocking and
   AES256 encryption remain enforced by the same script.

5. **Three account guards remain in force.**
   `deploy.ps1` compares `aws sts get-caller-identity` with
   `expected_account_id` before any backend action, `backend.hcl` declares
   `allowed_account_ids = ["911352156609"]`, and `guards.tf` fails the plan
   through a `terraform_data` precondition. The bucket name embeds the account
   ID and is cross checked against `expected_account_id`.

6. **Production defaults are stricter.**
   `lb_enable_deletion_protection = true` protects the production load
   balancer, while QA keeps the default `false`. `terraform destroy` on
   production requires `-ConfirmDestroy` **and** `-AllowProdDestroy`, so it is
   blocked by default. `apply` regenerates the plan, verifies that the saved
   plan belongs to the selected environment and applies only that file.

7. **Production entry point mirrors QA.**
   The HTTP listener returns the fixed response `HuellaMap prod - OK` with
   status 200 until application targets exist, using the same reusable
   `modules/load-balancer`. No NAT gateway, no EC2, no Auto Scaling Group and
   no new microservice is introduced.

8. **Credentials are never versioned.**
   Only profile names, account IDs and regions appear in the repository.
   Renewal is performed with `aws configure --profile huellamap-qa` and
   `aws configure --profile huellamap-prod` on the workstation, and by
   refreshing the GitHub secrets `AWS_ACCESS_KEY_ID`,
   `AWS_SECRET_ACCESS_KEY` and `AWS_SESSION_TOKEN` for CI.

## Consequences

- The first production plan contains the complete stack (networking, security
  and load balancer) because the production state starts empty.
- Two Application Load Balancers bill concurrently: about US$24 per month for
  QA and about US$24 per month for production (ADR 0002 price reference), so
  roughly US$48 per month while both exist.
- `backend.prod.local.hcl` and `environments/prod/.terraform` are local,
  ignored artifacts; state and plans are never committed.
- Local runs must pass `-AwsProfile` explicitly, otherwise the default
  credential chain fails fast when no credentials are configured.
- The `dev` to `qa` to `prod` branch flow and the GitHub Environment approval
  gates remain the promotion mechanism for production changes.
