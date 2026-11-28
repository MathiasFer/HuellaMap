# ADR 0001: Single Codebase Multi Environment Strategy

- Status: Accepted
- Date: 2026-11-28
- Ticket: HM-16
- Related: HM-14 (repository and branching), HM-15 (Terraform bootstrap and remote state)

## Context

QA and Production run in independent AWS Academy accounts. HM-15 established a
remote state bucket per account and a single state key per environment
(`qa/terraform.tfstate`, `prod/terraform.tfstate`). The team needs network
infrastructure for both environments without duplicating Terraform code, and
without exposing credentials or publishing unnecessary cost in AWS Academy.

AWS Academy imposes additional constraints:

- Credentials are temporary and must be renewed manually after each lab.
- Several AWS APIs are denied, including `s3:GetBucketObjectLockConfiguration`
  and every `servicequotas` operation.
- Cost must stay at zero whenever possible.

## Decision

1. **One root module for all environments.**
   All Terraform configuration lives in `infrastructure/terraform/stacks/platform`
   and is identical for QA and Production. No `.tf` file is duplicated per
   environment.

2. **Environment directories hold data only.**
   `infrastructure/terraform/environments/<env>` contains `backend.hcl`,
   `env.tfvars` and a `README.md`. These files carry the differences between
   environments: state key, allowed account ID, region, CIDR blocks and tags.

3. **Initialization data is separated per environment.**
   `deploy.ps1` exports `TF_DATA_DIR` pointing to
   `environments/<env>/.terraform`. Backend metadata, downloaded providers and
   plan files therefore never collide between environments, while the single
   `.terraform.lock.hcl` in the stack stays shared because the provider
   requirements are identical.

4. **One state key per environment.**
   QA uses `qa/terraform.tfstate`, Production uses `prod/terraform.tfstate`,
   preserving the remote state structure documented in HM-15. No state
   migration is performed at any time: `deploy.ps1` always runs
   `terraform init -reconfigure`.

5. **Account validation on three layers.**
   - `deploy.ps1` compares `aws sts get-caller-identity` with
     `expected_account_id` before invoking Terraform.
   - The S3 backend declares `allowed_account_ids`.
   - A `terraform_data` precondition in `guards.tf` fails the plan when the
     caller identity does not match `expected_account_id`.

6. **Network design without NAT.**
   The VPC spans two availability zones with two public and two private
   subnets. Only the public route table has a default route to the internet
   gateway. No NAT gateway is created, so hourly cost is zero. An S3 gateway
   endpoint is implemented behind `enable_s3_gateway_endpoint` (disabled by
   default) because it also has no hourly cost.

7. **Microservice ports are never exposed publicly.**
   Three security groups isolate the load balancer, the application tier and
   the data tier. Security group rules are declared as standalone
   `aws_security_group_rule` resources so that mutually referencing rules do
   not create a Terraform cycle.

8. **Only non sensitive parameters are versioned.**
   `env.tfvars` and `backend.hcl` contain identifiers, regions and CIDR blocks.
   Credentials stay in the developer workstation or in GitHub Actions secrets
   and are never written to the repository.

## Consequences

- Changing an environment means editing two files, never the code.
- `terraform` must always be executed through `deploy.ps1`; running it manually
  without `-var-file` and `-backend-config` fails fast by design.
- Private subnets have no internet egress. Workloads that need outbound
  connectivity require either NAT (hourly cost), interface endpoints (hourly
  cost) or placement in the public subnets. The decision is deferred to the
  ticket that introduces compute resources.
- Production cannot be planned until the HM-15 bootstrap runs in the production
  account and the templates in `environments/prod` are completed.
- CI credentials are temporary AWS Academy credentials refreshed manually;
  all other automation is self contained.
