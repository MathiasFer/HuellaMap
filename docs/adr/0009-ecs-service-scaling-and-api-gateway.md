# ADR 0009: ECS, Per-Service Scaling and API Gateway

- Status: Accepted (QA-only pilots implemented; application workloads deferred)
- Date: 2026-12-08
- Ticket: HM-36
- Related: HM-17 (load balancer), HM-19 (Amazon ECR), HM-20 (EC2 compute and
  Auto Scaling), HM-22 (n8n automation), HM-35 (university origin and TLS),
  ADR 0002 (public load balancer), ADR 0004 (Amazon ECR), ADR 0005 (EC2 Auto
  Scaling compute), ADR 0008 (n8n automation)

## Context

HM-36 is a conditional, timeboxed feasibility study. ECS, per-service auto
scaling and AWS API Gateway may only be implemented if the AWS Academy lab
permissions allow them; the study itself is mandatory and the implementation
is not. The existing platform already runs an internet-facing ALB (HM-17),
three private ECR repositories (HM-19) and an EC2 launch template plus Auto
Scaling Group (HM-20). This decision must not replace or duplicate that
infrastructure.

Lab constraints verified in account `485209667102`:

1. The learner principal is implicitly denied creating IAM roles and attaching
   policies. `LabRole` is the only role that trusts ECS tasks, and it carries
   broad Academy permissions rather than least privilege.
2. Academy denies `ec2:StartInstanceRefresh`, so controlled rolling
   replacement is unavailable.
3. An automatic EC2 replacement was denied `kms:Decrypt` on the AWS-managed
   `alias/aws/ebs` key and then failed with `Client.InternalError`; a manual
   replacement with the same encrypted configuration succeeded. Encryption
   must be preserved.
4. The QA account is `485209667102` in `us-east-1`; production is out of scope.

## Decision

**Go/no-go summary**

| Item | Decision | Scope |
| --- | --- | --- |
| ECS / Fargate | **Go** for an isolated synthetic QA pilot; **Conditional go** for isolated Identity; **No-go** for real Reports | QA only, parked at zero tasks by default |
| Per-service auto scaling | **Go** for the synthetic ECS service; **No-go** for real service-level scaling | Independent of the application ASG |
| API Gateway | **Go** for HTTP API in front of an internal ALB origin; **No-go** for the internet-facing-ALB origin topology | QA pilot, default execute-api hostname |

1. **ECS: Go for a synthetic Reports pilot, conditional go for isolated Identity, No-go for real Reports.**
   A separate `reports-ecs` module runs one Linux/x86 Fargate task in the
   public subnets, pinned by image digest, with a static health responder and
   no application role, secrets or data security-group rules. It is gated to
   QA, defaults to zero tasks, and never touches the application ASG, the
   persistent data host or the existing listeners. Application mode is
   implemented in Terraform but rejected by a plan guard until two authorized,
   distinct same-account execution and task roles with `PassRole` exist; the
   only available `LabRole` is explicitly rejected for Reports application mode.

2. **Per-service scaling: Go for the synthetic service, No-go for real
   services.**
   An Application Auto Scaling target-tracking policy on
   `ECSServiceAverageCPUUtilization` at 60 percent, bounded between one and
   two tasks, scaled the isolated synthetic service out and back in without
   affecting the application ASG. The ECS service-linked role was created
   successfully. Real Reports traffic stays on the existing EC2 application
   ASG because least-privilege task roles are unavailable. The documented
   fallback for genuine per-service isolation is independent EC2 Auto Scaling
   Groups per service on the existing compute tier, which needs no new IAM
   permissions; it is not implemented because it would change the delivered
   academic topology.

3. **API Gateway: Go for HTTP API with an internal ALB origin, No-go for the
   internet-facing ALB origin.**
   An HTTP API with a VPC Link, Keycloak JWT authorizer, three public and six
   protected routes, throttling and redacted access logs was created in QA.
   The original design pointing the VPC Link at the internet-facing ALB failed
   with `INTEGRATION_NETWORK_FAILURE` and no origin response, even though the
   same ALB answered direct HTTPS and synthetic-listener probes. Replacing
   the origin with an internal ALB in the isolated subnets returned the
   expected 200/401/403/404/429 responses. The pilot therefore keeps the
   existing public listener and adds the internal origin; the default
   execute-api hostname is used only for controlled testing, and no DNS,
   Cloudflare or frontend cutover is included. The pilot remains an explicit
   QA overlay.

4. **Preserve existing security controls and production.**
   No security group, TLS, secret, listener, bucket, volume or data-plane
   control is weakened. The pilots are opt-in overlays that default to off in
   every other environment, and no production resource is changed. Rollback is
   a reviewed targeted plan that removes only pilot resources and the single
   in-place ASG update that detaches the private target group.

5. **QA recovery limits.**
   QA pins the verified AL2023 AMI `ami-000d209a4fc9822c4` to avoid implicit
   roll-forward. Automatic instance replacement may still be denied the
   managed-key decrypt, and `StartInstanceRefresh` stays unavailable, so
   controlled replacement and recovery follow the documented manual procedure.

## Block 3B: Academy execution role exception

The dedicated application role requirement applies to application AWS API calls.
Identity uses Keycloak JDBC and no AWS API integration. In AWS Academy QA,
LabRole as executionRoleArn is acceptable for an isolated Identity pilot without
taskRoleArn. Container code receives only synthetic service-specific secrets.
LabRole remains broad at the ECS agent, and task registration and PassRole
remain privileged deployment operations. The current Reports S3 workload needs
a resource-scoped application role and remains on EC2.

The prepared QA overlay runs one real Keycloak image with disposable loopback
PostgreSQL, or parks at zero tasks. It adds no ingress rules, listeners or
routes. A live startup check and a separate TLS-protected database rehearsal
are required before evaluating a real Identity cutover.
See [the pilot review and runbook](../hm-36-identity-fargate-pilot.md).

## Consequences

- The platform keeps the existing ALB, EC2 application ASG, persistent data
  host, ECR and TLS configuration as the delivered academic topology.
- The ECS and HTTP API pilots are optional QA demonstrations. They add cost
  only when enabled: an internal ALB at roughly USD 0.0225 per hour plus LCUs,
  Fargate task time, and HTTP API/CloudWatch usage. Both default to off.
- Migrating the real Reports workload to Fargate or adding durable per-service
  scaling requires Academy-approved least-privilege roles with `PassRole`, or
  a separately authorized sandbox; it is tracked as future work.
- The VPC Link failure against the internet-facing ALB is unresolved at the
  AWS mechanism level; the working internal-origin design is the accepted
  pattern, and the failing topology is not used.
- Evidence, runbooks and rollback procedures are recorded in
  [HM-36 QA recovery](../hm-36-qa-recovery.md),
  [HM-36 Reports HTTP API](../hm-36-reports-http-api.md),
  [Reports Fargate pilot](../../infrastructure/terraform/environments/qa/reports-ecs-pilot.md)
  and [synthetic ECS auto scaling](../../infrastructure/terraform/environments/qa/reports-ecs-autoscaling.md).

## Real service pilots

The shared QA pilot cluster hosts independent real Identity and Reports
services, distinct from the earlier synthetic Reports service. Both are
parked in the canonical QA configuration and use LabRole only for ECS
execution. See [deployment, validation and migration](../hm-36-real-fargate-services.md).

## Managed database migration

ADR 0010 records the private, encrypted RDS target, TLS evidence,
migration rehearsal and the cutover and rollback gates. See
[Amazon RDS PostgreSQL](0010-amazon-rds-postgresql.md).

## Deployed QA closure

Identity and Reports are serving real QA traffic from ECS Fargate. See the [deployed architecture and Sprint 2 handoff](../hm-36-sprint-2-handoff.md) for the public and API Gateway paths, live scaling evidence, remaining drift and delivery interfaces. The earlier pilot decisions above document how the project reached the deployed state.
