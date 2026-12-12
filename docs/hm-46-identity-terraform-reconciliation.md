# HM-46 Identity Terraform reconciliation

Status as of 2026-12-12. Repository reconciliation is complete and the canonical QA plan has zero
Identity actions. No `apply`, `import`, `state rm`, `state mv` or `state push` was executed, and
no AWS resource was changed. The live Identity service, its RDS database and Keycloak data were
not touched.

## Evidence

All AWS calls were read-only. The account is QA `485209667102` in `us-east-1`, using the Academy
`voclabs` role. State is read from `s3://huellamap-tfstate-485209667102-us-east-1/qa/terraform.tfstate`.
Bucket versioning is enabled. Baseline version: `iwWK5TxfGSr9GkfHQr9V2yc2Y69hydN9`, written
2026-12-11T22:37:41Z. Every plan ran with `-lock=false` and was not saved to a file. Plan text and
init data stayed outside the repository.

| Plan (canonical `environments/qa/env.tfvars`) | Result |
|---|---|
| Before the fix | `2 to add, 2 to change, 2 to destroy`. Identity pilot task definition replaced and its service updated. Reports synthetic pilot task definition replaced and its service updated. |
| After the fix | `1 to add, 1 to change, 1 to destroy`. Only the Reports synthetic pilot remains (see Out-of-scope drift). **Zero Identity actions.** |

PROD was not planned. The HM-46 delivery instructions forbid any PROD operation, so the issue's
read-only PROD plan remains pending for an explicit PROD authorization. In the repository,
`environments/prod/env.tfvars` declares none of `identity_qa_ecs`, `identity_ecs_pilot` or
`postgres_rds`. Every Identity resource is therefore absent from PROD, and the QA resources carry
account and region preconditions.

## Identity resource inventory and ownership

| Resource (QA) | Live identifier | Terraform address | Owner |
|---|---|---|---|
| ECS cluster (shared with Reports pilots) | `huellamap-qa-identity-fargate` | `aws_ecs_cluster.identity_pilot[0]` | Terraform |
| Live Identity service, 1 task, rolling 100/200, circuit breaker | `huellamap-qa-identity` | `aws_ecs_service.qa_identity["live"]` | Terraform; image changes are made through Terraform with a new digest |
| Live task definition, 1 vCPU / 3 GiB, digest `sha256:8223d2af…`, RDS CA init container | `huellamap-qa-identity:1` | `aws_ecs_task_definition.qa_identity["live"]` | Terraform |
| Security group (ALB 8080 in; JGroups 7800/57800 self; 443 out) and its seven rules | `sg-02a6acbf32f617b6d` | `aws_security_group.qa_identity["live"]` and its rules | Terraform |
| IP target group, health check `/auth/realms/huellamap/.well-known/openid-configuration` | `huellamap-qa-identity-ecs` | `aws_lb_target_group.qa_identity["live"]` | Terraform |
| Public HTTPS listener rule, priority 240, host plus `/auth*` | priority 240 | `aws_lb_listener_rule.qa_identity["live"]` | Terraform |
| Log group, 7 days | `/ecs/huellamap-qa-identity` | `aws_cloudwatch_log_group.qa_identity["live"]` | Terraform |
| RDS instance (shared, `keycloak` database), deletion protection, final snapshot | `huellamap-qa-postgres` | `module.postgres_rds[0].aws_db_instance.this` | Terraform (`prevent_destroy`) |
| RDS ingress/egress for live Identity | `sg-07c77796530ecd798` rules | `module.postgres_rds[0]…application["ecs_identity_live"]` | Terraform |
| Parked Identity pilot: service with 0 tasks, task definition, security group, log group | `identity`, `huellamap-qa-identity-fargate:4`, `sg-07cdfc9b836939b5b` | `aws_ecs_service.identity_pilot[0]` and related | Terraform |
| ECR repository | `huellamap/identity-service` | `module.ecr.aws_ecr_repository.this["identity-service"]` | Terraform |
| Execution role | `LabRole` | Referenced by ARN only | AWS Academy; cannot be managed |
| Secrets: `/huellamap/qa/rds/cutover/keycloak/DB_PASSWORD`, `/huellamap/qa/identity-ecs-pilot/*` and others | SSM SecureString | Referenced by ARN only | Outside Terraform by design; no values in state |
| Compute marker `/huellamap/qa/compute/activation/identity-service` (value `ecs`) | SSM String | `data.aws_ssm_parameter.qa_identity_compute["live"]` | Operator-owned writer fence, read by a precondition |
| Keycloak realm, users and sessions | `keycloak` database | None | Runtime data; never managed by Terraform |

No live Identity resource is missing from state, so no import or `moved` block is required. There is
no ECS Application Auto Scaling target for Identity. Its replica count is the Terraform input
`identity_qa_ecs.desired_count`. The HM-36 one-to-two scaling evidence was produced through that
input.

## Drift found and its disposition

| Drift | Cause | Disposition |
|---|---|---|
| `aws_ecs_task_definition.identity_pilot[0]` must be replaced; `aws_ecs_service.identity_pilot[0]` updated in place | The parked pilot's probe container embedded `tests/identity/test_oidc_integration.py` with `filebase64`. Revision 4 was registered with the file as of `7222d45` (SHA-256 `01e80271…`). HM-36 commit `5508e8d` later changed the test, so the rendered task definition changed. The other attributes in the diff (`portMappings = []`, `volume`) are provider normalization shown inside the replacement, not real differences. | **Corrected.** The pilot now embeds a pinned copy, `stacks/platform/files/identity-pilot-oidc-probe.py`, byte-identical to revision 4. A precondition fails the plan if its hash changes without review. The plan shows no change, and test edits no longer affect infrastructure. |
| Live Identity service, task definition, routing, security groups, RDS | None | None needed: the plan shows no difference. |

No `ignore_changes` was added. Runtime-only attributes (running count, task ARNs, deployment
history) are not part of the configuration.

## Out-of-scope drift (not Identity)

`module.reports_ecs[0]`, the parked synthetic Reports pilot with 0 tasks, still plans a task
definition replacement. The deployed revision 5 ends its command with an extra newline and stores
`hostPort = 8080`, while the module renders a single trailing newline and omits `hostPort`. This
is Reports configuration and was left unchanged. HM-37 needs it resolved, or a service-scoped plan,
before a whole-stack plan can be required to be empty. `reports_real_pilot` embeds the same test
files with `filebase64`, so it has the same latent coupling. It matches today.

## Applying the reconciliation

The repository change only alters how the parked pilot reads its probe file. The rendered task
definition is identical, so no state mutation, apply or deployment is required for Identity.
Verify it:

```powershell
$env:AWS_PROFILE = "huellamap-qa"
terraform -chdir=infrastructure/terraform/stacks/platform init -backend-config=../../environments/qa/backend.hcl
terraform -chdir=infrastructure/terraform/stacks/platform plan -lock=false -var-file=../../environments/qa/env.tfvars
# Expect no aws_ecs_*identity*, aws_lb_*qa_identity*, aws_security_group*identity* or module.postgres_rds actions.
```

If a future reconciliation does need a state change, use this procedure:

1. Back up the state. The bucket is versioned; record the current version ID, then save a local
   copy outside the repository. It contains sensitive values.
   `aws s3api list-object-versions --bucket huellamap-tfstate-485209667102-us-east-1 --prefix qa/terraform.tfstate --max-items 1`
   and `terraform state pull > <protected path>/qa-<UTC timestamp>.tfstate`.
2. Prefer declarative `import {}` or `moved {}` blocks reviewed in a plan over CLI state commands.
   Apply only with a saved plan stored in a protected location and reviewed for zero destroy or
   replace on Identity and RDS.
3. To restore, copy the recorded version back as the current object:
   `aws s3api copy-object --bucket huellamap-tfstate-485209667102-us-east-1 --key qa/terraform.tfstate --copy-source "huellamap-tfstate-485209667102-us-east-1/qa/terraform.tfstate?versionId=<id>"`.
   Alternatively run `terraform state push <backup>` with explicit approval. Then rerun the plan.

Rollback of this repository change is a revert of the commit. The rendered infrastructure is
identical in both versions.

## Open acceptance criteria

- The read-only PROD plan is **not authorized and not verified**. It remains open for #71 until
  PROD access is explicitly approved.
- The whole QA stack plan is **not** zero-drift. Only the Identity scope is zero. The remaining
  actions belong to the parked Reports synthetic pilot.
- The CI plan step without drift for Identity belongs to HM-37.

## HM-37 prerequisites

1. Resolve the parked Reports synthetic pilot drift (`module.reports_ecs[0]`), or scope the plan
   gate per service, before requiring an empty whole-stack plan.
2. Decouple `reports_real_pilot` from the live test files it embeds with `filebase64`, as done here
   for the Identity pilot.
3. Run the read-only PROD plan once it is authorized, and record its differences.

## HM-37 requirements for Identity

- **Ownership.** Terraform owns every Identity resource listed above. Secrets, the compute marker
  and Keycloak data stay outside Terraform. Do not add Identity autoscaling without an explicit
  decision; the replica count is `identity_qa_ecs.desired_count`.
- **Release.** Build and test Identity independently, push to ECR, and change only
  `identity_qa_ecs.digest`. The plan must show an in-place update of
  `aws_ecs_service.qa_identity["live"]` and a replacement of
  `aws_ecs_task_definition.qa_identity["live"]` (a new revision), and nothing else. The circuit
  breaker rolls back a failed deployment.
- **Rollback.** Restore the previous digest in the inputs and apply. The prior revision stays
  registered until it is deregistered by a later replacement. Keep the RDS schema backward
  compatible; Keycloak upgrades that migrate the schema need a database snapshot first.
- **Inputs and outputs for the workflow.**
  - Inputs: environment (QA only until PROD onboarding), service `identity`, image digest, source
    commit, and approval for apply.
  - Outputs: plan summary, task definition ARN and revision, service deployment ID, digest, and a
    readiness check (OIDC discovery and JWKS return HTTP 200).
- **Plan gate.** `terraform plan -detailed-exitcode` plus a filter of `terraform show -json` on
  `resource_changes[].address` matching `identity`. Fail if any Identity change is a delete or
  replace, or appears without a digest change. The whole-stack gate needs the Reports pilot drift
  resolved first.
- **Offline test.** Run
  `terraform -chdir=infrastructure/terraform/stacks/platform test -var-file=../../environments/qa/env.tfvars`
  after `init -backend=false`. It uses mocked providers and needs no credentials.
