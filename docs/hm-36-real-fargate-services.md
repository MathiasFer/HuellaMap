# HM-36 real Fargate service pilots

## Deployment model

The approved Academy QA account is 485209667102 in us-east-1. The Identity pilot cluster also hosts the independent real Reports pilot service. The zero-task synthetic Reports service remains in its original cluster. The real pilots use separate security groups, log groups, task definitions, service counts and immutable ECR digests. They use LabRole solely as ECS executionRoleArn. No taskRoleArn is configured. CloudWatch retention is seven days. There is no inbound rule, load balancer or real data route for these initial tasks. Public IPv4 is used for HTTPS image pulls and AWS control-plane calls in the existing public subnets, which have an Internet Gateway. The baseline keeps both services at zero without an overlay.

Identity bootstraps the repository realm into disposable task-local PostgreSQL. The OIDC test container uses the repository's existing pure Python protocol suite against task loopback only. Reports runs the actual approved ECR artifact and Flyway against isolated PostGIS. SeaweedFS uses the existing ObjectStorage S3 adapter with synthetic credentials and a synthetic SSE key. The storage endpoint is loopback. Reports protects all normal secured routes. The initial placeholder issuer is intentionally unreachable and cannot authorize a user. The authenticated E2E overlay pins the live Identity task's private IP for the private TLS issuer. It is valid for a single task deployment only.

## Single-task TLS activation

Cloud Map CreatePrivateDnsNamespace was explicitly denied to the Academy
learner. The private issuer uses the hostname
identity.fargate-pilot.huellamap.internal, native Keycloak TLS, and a synthetic
CA injected from the QA pilot SSM prefix. The Keycloak certificate must cover
that hostname and must not be expired. Only the Reports pilot SG can connect
to the Identity pilot SG on TCP 8443. The internal host mapping is limited to
the pilot task processes. Neither the existing VPC DNS nor a QA listener changes.

Use the QA env.tfvars as the base. In the activation overlay copy the
identity_ecs_pilot object, set private_https=true and desired_count=1, and
deploy it first. Check ECS for HEALTHY before reading privateIPv4Address from
the task ENI attachment. Copy reports_real_pilot into the overlay, set
identity_private_ip to that private address and desired_count=1. Review the
saved plan in JSON before applying. Reports merges the pilot CA into a
copy of the default JVM truststore and validates the original hostname.
Identity replacement requires refreshing the address and revalidating Reports.
This task-IP mapping is a pilot mechanism and does not support autoscaling.
A stable private HTTPS route is required for a persistent rollout.

## Planned private integration

The persistent QA PostgreSQL instance returned ssl=off. An independently reviewed TLS rollout is required before any ECS service connects to it. Use independently provisioned test databases and least-privileged database users on the data instance only after the disposable tasks pass. Admit TCP 5432 solely from the corresponding service SG and verify PostgreSQL CA and hostname with sslmode=verify-full. Keep separate Flyway and runtime database permissions if possible. Establish a private pilot issuer and TLS trust chain, then validate discovery, JWKS, role and audience without changing existing issuer and redirects. Keep production listeners and authorizers intact.

Attach distinct IP target groups for ECS to reviewed internal ALB rules, and use separate API Gateway routes or a separate stage with a distinct integration and authorizer. Verify that no pilot action modifies the route match for the public application. Keep QA backend authorization. Check negative token and ownership cases, 401/403/404/429 status, multipart limits, timeout budget including Groq, and healthy registration/deregistration. Restrict n8n TCP 8443 to explicitly approved application SGs, import its verified CA into a merged trust store and retain HTTPS enforcement. Use synthetic n8n credentials and topics or an isolated workflow. Validate Kafka advertised listeners, isolated topic/group, retry and deduplication before enabling an outbox worker. Use a separate Groq key and bounded synthetic traffic.

## Amazon S3 gate

The live EC2 profile and the Academy ECS role share LabRole policies. Simulation allowed S3 access to real QA buckets and unrelated SSM access. S3 policies and endpoints constrain storage traffic without reducing the role's other permissions. Prefer an approved ECS application role with GetObject, PutObject and DeleteObject only under the Reports image prefix. An approved intermediary remains an option behind ObjectStorage, but requires an architecture review before implementation. It must authenticate the calling workload using verified TLS, restrict operations and bucket/key prefixes, enforce ownership and body limits, sign only authorized requests, separate its credentials from the caller, and meet availability, latency and operational requirements. The current SeaweedFS pilot is disposable. The real QA S3 backend stays in place.

## Scaling gate

Keep each disposable task at a maximum of one. Before enabling target tracking, use a separate persistent test database shared among the replicas of each service, and a shared object store for Reports. For Identity validate Keycloak's supported cache discovery, transport and session/refresh/logout across replicas and after replacement. For Reports validate database pool pressure, outbox locking, Kafka rebalances and partition count, duplicate delivery, failed-event recovery and process-local Groq limits. Then add independent Application Auto Scaling targets (minimum 1, maximum 2, CPU 60%, configurable cooldowns). Demonstrate scale-out and scale-in independently and capture metrics, target registration and EC2 ASG state. Parking at zero requires disabling the scaling target before reducing desired count.

## Migration and rollback

Review a QA plan before any live routing. Record existing digests, task definitions, target registrations, database backup and recovery evidence. Back up Keycloak's database including realm, users and signing keys, and verify restore in isolation. Back up Reports and preserve its S3 bucket, object keys and policy. Validate schema compatibility between old and new images. Keep the public frontend and both existing ALBs. For a non-clustered Identity cutover, coordinate a single writer and test old-version rollback against the resulting schema before allowing traffic. For Reports, prevent simultaneous uncontrolled schema migration and outbox processing. Move one service at a time. If health, auth or data checks fail, restore the prior listener route and image/task revision, with a separately approved restore if schema compatibility requires it.

For pilot-only parking, generate a plan with QA env.tfvars and no activation overlay. Inspect JSON and permit only desired-count updates for the two real pilot services. Apply the saved reviewed plan and verify each reports desired and running count zero. Pilot-local data disappears when its task stops. A subsequent plan may also need an expected Reports task revision to remove the ephemeral IP while parking. Keep the canonical configuration, isolated SSM parameters and log groups for reproducibility and evidence.

## HM-37 interfaces

Keep Nx affected detection and image builds independent for Identity and Reports. Publish immutable digests in the release manifest. Render a complete task definition per service using its environment-specific settings and explicit SSM references, and register only a changed definition. Point only the matching service at that revision. Use an environment-scoped CI concurrency key with protected approval and a bounded steady-state wait, then validate deployment state, registered target health and service E2E. Save the previous validated revision and return that service to it on failure. Avoid creating a second controller for Terraform-managed task definitions: either apply the reviewed service Terraform configuration on deployment or define an explicitly approved ownership boundary with drift tests before using UpdateService directly. Promote the same approved digest to PROD after its separate review. No PROD activation is included here.

Approximate Linux/x86 Fargate compute plus public IPv4 at published us-east-1 rates: Identity 1 vCPU/3 GiB about USD 0.059/hour and Reports with dependencies 1 vCPU/4 GiB about USD 0.063/hour, excluding logs and transfer. With both parked there is no task CPU, memory or task public IPv4 hourly charge.

## Canonical plan check

From the repository root, use the QA profile and the already initialized QA
backend. The following commands review the plan without deploying anything.

~~~powershell
$env:AWS_PROFILE = 'huellamap-qa'
$env:AWS_REGION = 'us-east-1'
if ((aws sts get-caller-identity --query Account --output text) -ne '485209667102') { throw 'Wrong QA account' }
$qa = (Resolve-Path infrastructure/terraform/environments/qa).Path
$env:TF_DATA_DIR = "$qa/.terraform"
$platform = '-chdir=infrastructure/terraform/stacks/platform'
$plan = "$env:TEMP/hm36-qa-canonical.tfplan"
terraform $platform plan -input=false "-var-file=$qa/env.tfvars" "-out=$plan"
if ($LASTEXITCODE -ne 0) { throw 'QA plan failed' }
terraform $platform show -json $plan | python tests/cicd/test-hm36-pilot-plan.py
~~~

The API Gateway native JWT authorizer fetches discovery and signing keys
from the configured issuer. A task-local hostname mapping and private CA
used by ECS consumers do not configure issuer access for API Gateway. Keep
the existing QA authorizer and integration. Before a protected pilot route
is added, verify a separately approved issuer/JWKS route that API Gateway
can reach, or review a private JWT authorizer design. Preserve independent
JWT validation inside Reports.

To recreate missing synthetic parameters without reading or overwriting
existing values, run from the repository root:

~~~powershell
python scripts/provision-ecs-pilot-secrets.py --openssl 'C:/Program Files/Git/usr/bin/openssl.exe'
~~~

The synthetic leaf and CA expire after 30 days. Before a new activation,
check expiry and review replacement of the three isolated TLS references
as a set while the pilot is parked. Keep unrelated QA parameters intact.

## Validation evidence

The candidate images were published under the pilot-only ECR tag
hm36-isolated-20261209003731. Terraform deployed each candidate by digest
without updating the EC2 application release.

- Identity revision 3 reached HEALTHY. The in-task probe exited 0 after
  validating TLS, discovery, JWKS, self-registration, S256/redirect rules,
  JWT claims, five-minute access tokens, rotating refresh, replay rejection,
  logout, and a second login for the same user.
- Reports revision 4 reached HEALTHY and completed the cross-task E2E in
  private TLS. It applied all six Flyway migrations on isolated PostGIS.
  Two users verified ownership, multipart upload, private photo retrieval,
  public listing, edits, closure, and logout. A consented photo URL was
  redeemed without a bearer token. SeaweedFS rejected unsigned and tampered
  URLs and rejected the original after expiry; Reports then refused to
  issue a new URL. The signer and client both explicitly use the same
  loopback SeaweedFS address. No URLs or tokens are printed by the probe.
- The final Reports task took about 75 seconds from ECS task creation to
  startedAt. CloudWatch returned no service CPU or memory datapoints for the
  queried window. Reservations were 1 vCPU/3 GiB for Identity and
  1 vCPU/4 GiB for Reports.
- The two service revisions were deployed independently. The private issuer
  mapping is task-specific and intentionally excluded from canonical parked
  configuration. Real scale-out and scale-in remain unvalidated.
- Local regression passed 101 Maven tests, six realm checks, the Identity
  protocol suite and the Reports E2E. A local load check sent 120 requests
  per service at concurrency eight with zero errors. Identity p50/p95/p99
  were 16.3/72.9/276.9 ms and Reports were 15.5/37.8/68.0 ms.
- Terraform module tests passed 6/6 for ECS and 4/4 for HTTP API. Both ALB
  target groups remained healthy. The QA public health and Gateway list
  returned 200 and the anonymous protected Gateway request returned 401.

The final TLS-enabled Identity task reached startedAt about 129 seconds after
creation. After E2E, the reviewed parking plan updated both service desired
counts to zero and replaced only the disposable Reports task revision to
remove the peer IP. ECS reported 0 desired/running/pending for both services.
The complete canonical QA plan then reported no changes and the park
regression passed. The existing n8n proxy was active, n8n health returned
200, and PostgreSQL, Kafka and Elasticsearch were healthy. Public QA and the
existing HTTP API returned 200 after parking.
