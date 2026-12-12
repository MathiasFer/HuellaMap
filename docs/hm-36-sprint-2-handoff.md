# HM-36 QA closure and Sprint 2 handoff

**Status as of 2026-12-11.** Identity and Reports serve live QA traffic on ECS Fargate. The last post-cutover witness recorded eight unpublished Reports outbox rows. The closure changes documentation only.

## Deployed QA architecture

```mermaid
flowchart LR
    Browser["QA browser"] -->|"HTTPS"| Public["Public ALB"]
    Client["API clients"] -->|"HTTPS /pilot"| Gateway["API Gateway HTTP API"]
    Gateway -->|"VPC Link / HTTPS"| Internal["Internal Reports ALB"]
    Public -->|"/auth"| Identity["Identity / Keycloak<br/>ECS Fargate"]
    Public -->|"/api/reports"| Reports["Reports<br/>ECS Fargate"]
    Public -->|"Default web routes"| Web["EC2 Nginx / frontend<br/>Pinned app rollback retained"]
    Internal -->|"/api/reports"| Reports
    Reports -->|"HTTPS discovery and JWKS"| Public
    Identity -->|"PostgreSQL verify-full"| RDS["Private Amazon RDS<br/>Identity and Reports databases"]
    Reports -->|"PostgreSQL verify-full"| RDS
    Reports -->|"mTLS TCP 8443"| NLB["Private storage NLB"]
    NLB --> BrokerA["Storage intermediary A"]
    NLB --> BrokerB["Storage intermediary B"]
    BrokerA -->|"Scoped STS session"| S3["Private QA S3<br/>report-images/"]
    BrokerB -->|"Scoped STS session"| S3
    RDS -.- Queue["Reports outbox<br/>8 unpublished in the last witness"]
    Data["Legacy QA data host<br/>Kafka, Elasticsearch, private n8n"]
    Queue -.-|"Publishing paused"| Data
```

The public hostname is `qa.huellamap.dynv6.net`. The Keycloak issuer remains `https://qa.huellamap.dynv6.net/auth/realms/huellamap`. API Gateway uses the existing `/pilot` stage, a VPC Link to the internal HTTPS listener, and JWT authorization on protected routes. Reports has an IP target group on each ALB. The public ALB continues serving the frontend through Nginx on the retained EC2 host. The original application containers remain available for controlled rollback with their production ports fenced while ECS owns compute.

## Cutover, rollback, and scaling evidence

| Check | Recorded QA evidence |
| --- | --- |
| Reports runtime | Accepted V3 digest `sha256:fd6bdada2472b5aeae0089e7bce300070eb2d228487d46bc25a9baafcb4033d4`, from source `df6182fed0f79a24bf3be5f9e51b4df7949d7b4f`. Flyway V1–V3 preserved. |
| Reports successful window | 195 seconds from EC2 fencing to authenticated acceptance. Both entry points returned public HTTP 200, anonymous protected HTTP 401, and authenticated listings for both accounts. Access to an existing image by either non-owner returned HTTP 403. Positive owner-image access was demonstrated in the isolated V3 acceptance. The disposable accounts held no owned photos for a live read-only repeat. |
| Reports rollback | The plan-log encoding failure and the HTTP 502 during rule propagation both triggered rollback. The pinned EC2 writer and prior routes recovered. CloudWatch attributed the 502 to the old EC2 target group. The successful window required three consecutive passing checks on both entry points before authenticated verification. |
| Identity scaling | One to two healthy Fargate replicas across two AZs in 84.6 seconds, then back to one. Discovery, JWKS and public Reports returned HTTP 200. The then-active Reports EC2 container kept its image, start time and RDS configuration. |
| Reports scaling | One to two healthy replicas on both ALBs in 132 seconds, then back to one. Both Reports listings returned HTTP 200 at two replicas. The Identity task ARN stayed the same. |
| Data and automation | The read-only witness confirmed RDS TLS, migrations 1,2,3 and eight unpublished outbox events. Reports Flyway and event workers remained disabled, and n8n delivery stayed paused. |

For rollback, stop ECS writers and verify zero tasks before switching the service marker to `ec2`. Restore the pinned EC2 container with its RDS configuration, verify readiness, and return the affected routes to EC2. Keep the preserved database and existing image objects in place. See the [acceptance checkpoint](hm-36-real-ecs-acceptance.md) and [Identity and RDS evidence](hm-36-rds-gates-recovery.md).

### Terraform drift

The last canonical QA plan had zero Reports actions. The parked Identity pilot still proposed replacing `aws_ecs_task_definition.identity_pilot[0]` and updating `aws_ecs_service.identity_pilot[0]`. The plan reported **1 addition, 1 change and 1 destroy** and also displayed a refresh notice for `module.data.aws_instance.this`. Keep the live Identity service separate from this parked-pilot reconciliation. No plan was applied during closure. HM-46 resolved the Identity part without a state change; see [HM-46 Identity Terraform reconciliation](hm-46-identity-terraform-reconciliation.md).

## Reusable ECS deployment interfaces for HM-37

| Interface | How to reuse it |
| --- | --- |
| Service configuration | Use the canonical `identity_qa_ecs` and `reports_ecs_intermediary` inputs as examples of separate digest, desired-count and route activation settings. The generic `reports_ecs` input also covers the isolated synthetic and dedicated-role native S3 modes. It is separate from the live intermediary input. |
| Immutable release | Build and test per service, publish to its ECR repository, and promote by digest. Use a reviewed plan with service-specific scope. Record the source commit, digest, task definition revision and deployment evidence in HM-37. |
| Task definitions | Carry service-specific environment and exact SSM ARN references. Use an execution role for image pull, logging and secret injection. Grant an application task role only for direct AWS access that a service actually requires. The Academy Reports intermediary exception is QA-scoped and grants no application task role. |
| Network and health | Use narrowly scoped security groups and dependency ports. For synchronous APIs, stage an IP target group and readiness gates before forwarding business routes. A Kafka-only worker needs task and consumer health signals even when it has no public route. |
| Writer ownership | Stage a replacement at zero desired count. For an existing writer, stop and fence the previous writer before starting the replacement. Use the service-specific SSM compute marker and guard, check readiness, then change routing separately. |
| Verification and recovery | Record observable state at one and two replicas, dependencies, authorization checks, route convergence and unaffected service identity. Preserve working rollback artifacts and keep activation of data migrations and event delivery in separate reviews. |

Implementation references include the [Identity stack](../infrastructure/terraform/stacks/platform/identity-qa-ecs.tf), [Reports QA stack](../infrastructure/terraform/stacks/platform/reports-qa-ecs.tf), [Reports ECS module](../infrastructure/terraform/modules/reports-ecs/), [QA environment inputs](../infrastructure/terraform/environments/qa/env.tfvars), and [HM-37 inventory](hm-37-delivery-inventory.md).

## Remaining integration work

1. **HM-37 delivery automation.** Encode the digest-based, service-scoped plan, readiness, route and rollback gates in CI. Make release evidence durable, including the parked Identity drift disposition.
2. **Reports data and events.** Review enabling Kafka/event publishing separately from deploying an image or a Flyway upgrade. Define replay, deduplication, offsets and ordering for the eight unpublished events before enabling delivery. Keep n8n paused until its consumer and webhook authorization are accepted.
3. **Storage operations.** Put the already deployed QA broker bootstrap and server certificate renewal on an operational schedule. The CSR sidecar renews running task identities. A newly scheduled task still requires an unexpired bootstrap credential.
4. **Live fixture coverage.** Add an authorized fixture for positive-owner photo access on QA without altering the preserved outbox baseline. Keep current negative live coverage and isolated positive evidence distinct.

## Sprint 2 service handoff

| Service | Proposed first increment and acceptance |
| --- | --- |
| Search Service | Build a private Kafka consumer against a versioned Reports event fixture and write to an isolated Elasticsearch index or alias. Cover deterministic document IDs, duplicate delivery, out-of-order updates, replay and index rebuild. Define which fields are searchable and expose a QA route only after the visibility and authorization contract is approved. |
| Analytics Service | Define the event contract and aggregate output first. Verify deterministic aggregation and deduplication with fixtures, plus behavior on late or duplicate events. Establish independent consumer state and document retention and access boundaries before publishing any dashboard or API. |

Start both services with isolated fixtures and independent consumer groups. Move to live QA event delivery only after the shared contract and replay plan are reviewed.
