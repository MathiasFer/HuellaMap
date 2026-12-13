# HM-36 Reports Fargate pilot

The platform stack leaves ECS off when `reports_ecs` is null. The base QA configuration keeps the synthetic pilot parked at zero tasks. The QA overlay
enables one Linux/x86 Fargate task with 0.5 vCPU and 2 GiB, and 14 days of
CloudWatch Logs retention. The Reports image is pinned by digest in the
environment overlay. Keep the QA release digest independent of Identity.

## Synthetic validation

The image runs a shell health responder instead of the Reports JVM. It serves
only a static health response and returns 404 for other paths. The execution
role is the Academy LabRole, the container has no application role, and the
task has no SSM references or networking rules for the data security group.
The public subnets and public task IPv4 provide outbound HTTPS. The task accepts
port 8080 only from the ALB security group.

ECS requires a target group associated with the ALB. The pilot uses a separate
IP target group and listener on 18080 with no security group ingress. Confirm
the actual ALB security groups have no rule covering that port before applying.
Health checks originate from the ALB. The 80/443 listeners, application ASG,
data EC2 instance and volumes, TLS protections and university origin settings
stay in place.

## Application security gate

QA currently exposes LabRole as the only role that trusts ECS tasks. The
existing ECS service-linked role handles target registration. Before enabling
application mode, obtain and review two authorized, distinct roles in the
same account, both with ECS tasks trust and deployer PassRole authorization:

- Execution role: ECR authorization plus pull actions on the Reports repository,
  log stream creation and writes in the Reports log group, and SSM GetParameters
  on the named Reports-only SecureStrings. Scope KMS Decrypt to the designated
  key and SSM usage if using a customer-managed key.
- Application role: Reports S3 object permissions and any required KMS access
  scoped to the Reports bucket and key. ECS injects credentials via the
  execution role; the application role does not need to read the SSM values.

Terraform passes references only. Provision individual SecureStrings outside
Terraform under `/huellamap/<environment>/reports-service/ecs/<ENV_NAME>`.
`REPORTS_DB_PASSWORD` is required. Supported optional names are
`GROQ_API_KEY`, `GEOCODING_API_KEY` and `N8N_WEBHOOK_SECRET`. Keep the existing
EC2 bundles intact. Supply the nonsecret Reports settings separately, including
HTTPS issuer and JWKS URLs. Never place credentials in plaintext settings,
tfvars, plan summaries or task logs. Application mode adds only the configured
PostgreSQL and Kafka TCP ports between the Reports and data security groups.
Validate private database access, Kafka behavior and Flyway compatibility before
running Reports against persistent data. Advance only with Academy-approved
roles or a separately authorized sandbox where least privilege is available.
The synthetic path remains available while the roles are blocked.

## Plan and rollback

From the repository root in PowerShell, after loading the QA profile:

```powershell
$env:AWS_PROFILE = 'huellamap-qa'
$env:AWS_REGION = 'us-east-1'
$qa = (Resolve-Path infrastructure/terraform/environments/qa).Path
$env:TF_DATA_DIR = Join-Path $qa '.terraform'
$stack = '-chdir=infrastructure/terraform/stacks/platform'
if ((aws sts get-caller-identity --query Account --output text) -ne '485209667102') { throw 'Wrong AWS account' }
terraform $stack init -reconfigure -input=false -lockfile=readonly "-backend-config=$qa/backend.hcl"
terraform $stack plan -input=false "-var-file=$qa/env.tfvars" "-var-file=$qa/reports-ecs-pilot.tfvars.example" "-out=$qa/hm36-pilot.tfplan"
terraform $stack show "$qa/hm36-pilot.tfplan"
# If unrelated QA drift is present, generate the isolated module plan for review.
terraform $stack plan -input=false "-var-file=$qa/env.tfvars" "-var-file=$qa/reports-ecs-pilot.tfvars.example" '-target=module.reports_ecs' "-out=$qa/hm36-pilot-only.tfplan"
terraform $stack show "$qa/hm36-pilot-only.tfplan"
```

After separate approval, apply only the inspected saved plan if changes are confined to the pilot module. Use the targeted plan when the full plan would change the ASG or its launch template. Verify the
rollout and target health through `aws ecs describe-services` and
`aws elbv2 describe-target-health` using the `reports_ecs` outputs, then check
the log group for `HM36_SYNTHETIC_HEALTH_START`. The ECS circuit breaker rolls
back a failed revision if a prior completed deployment exists. A first rollout
has no revision to return to. To park the pilot, use only the base QA tfvars and follow the
[auto scaling exercise cleanup](reports-ecs-autoscaling.md) if a scaling
policy is active. To remove the pilot entirely, explicitly pass
`-var=reports_ecs=null` in a separate plan targeted to `module.reports_ecs`.
Verify that all deletions are confined to the pilot before applying a reviewed
removal plan. Never destroy the platform stack.
