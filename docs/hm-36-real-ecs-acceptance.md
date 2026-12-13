# HM-36 Real Fargate acceptance and cutover decision

## Decision

Isolated acceptance passed for real Reports, clustered Keycloak and
the independent HTTP API. Keep the live EC2/RDS baseline. The decision
for the definitive migration is NO-GO until a permanent S3 identity or
broker architecture is approved, the task client-certificate renewal
design is exercised, and the production-path rollout is reviewed.

## Evidence

- Account 485209667102, us-east-1. The pilot used a dedicated private
  encrypted PostgreSQL 16.16 RDS instance, separate Reports and Identity
  databases, synthetic S3 objects and separate Terraform states. Six
  Reports schema files seeded only the fresh isolated database. Flyway
  stayed disabled at runtime. No real database, outbox or n8n delivery
  was changed.
- Reports used the newly published ECR digest
  sha256:2ffea464f8c184af770f14ab9dd3e95c013d71048f6e0f16d0aa858b075ea8f7.
  Identity reused sha256:8223d2afbbdeaa2c9fc0754a594b60e56193fa3da5bf550c17661537c2c5f3b6.
  Neither task definition had taskRoleArn, and both used LabRole only as
  executionRoleArn. The synthetic broker retained its previously proven
  IMDS and STS boundaries.
- Reports startup from ECS task creation to RUNNING was 32.6 seconds
  for the initial healthy revision and 32.5 seconds for the added
  replica. Spring reported 34.92 seconds to start in the first healthy
  revision. Two healthy IP targets were observed. Both instances
  returned the same persisted image and the ALB listed the rows
  created through the replica addresses. Manual one-to-two-to-one
  passed. The original task was retained during scale-out.
- Reports E2E, one and two tasks: authenticated image creation, owner
  download, unrelated user 403, anonymous download 401, consent
  enforcement, unsigned S3 rejection, genuine expired and altered
  signature rejection. Gateway used a synthetic issuer with an
  RSA discovery/JWKS endpoint. Separate Keycloak protocol acceptance
  used the real isolated cluster, not that synthetic issuer.
- Broker TLS server certificate and restricted STS session were rotated
  while the two Reports tasks remained running. Reports continued
  completing writes and downloads. While the broker was stopped, an
  owner download returned 500 and the non-owner remained 403. The
  owner recovered to 200 after 3453 ms. Fargate client identity was
  injected at launch. Live replacement of the task client certificate
  itself remains a separate acceptance requirement.
- Keycloak used Infinispan and JDBC discovery with private 7800/57800
  between its own tasks. Initial ECS startup was 35.2 seconds and the
  subsequent second replica reached RUNNING in 30.6 seconds. The
  original digest imported policy 900s/rotation off/max SSO 8h.
  A native bootstrap administrator and Admin REST reconciled the
  synthetic realm to HM-32 without replacing signing keys. The repeat
  probe verified the same issuer/JWKS on both nodes, PKCE login on
  one, refresh on the other, replay denial on the first and logout
  revocation on the second. Identity returned to one task. Separate
  ECS service/task revisions were retained and the other service's
  task definition did not change as a side effect.
- Gateway used the dedicated VPC Link and new internal ALB TLS listener.
  The ALB used the existing certificate and Gateway verified the TLS
  server name. A new HTTP API had only explicit test routes. Through
  Gateway, public and authenticated listing returned 200, absent or
  wrong-issuer credentials returned 401 and the backend denied a
  non-owner PATCH with 403. The private target hop carried synthetic
  HTTP traffic inside the dedicated security-group boundary. The
  live API, certificate binding and DNS were untouched.
- Automatic CPU scaling used target 15 percent for demonstration
  only, 1 to 2 tasks. Application Auto Scaling succeeded at 04:28:26 UTC
  after a 65-second activity. A previous activity was overridden by
  the staged issuer revision. Manually returned Reports to one and
  removed its experimental policy. Automatic scale-in was not
  exercised.

| Load and resources | Result |
|---|---|
| Reports one task, ALB listing | 120 requests, 0 errors, 52.8/s, p50 113.7 ms, p95 285.1 ms |
| Reports two tasks during rotation | 120 requests, 0 errors, 66.8/s, p50 96.3 ms, p95 298.1 ms |
| Reports two tasks after rotation | 120 requests, 0 errors, 82.3/s, p50 93.2 ms, p95 187.9 ms |
| Reports sustained load | 29,890 requests over 205 s, 0 errors, approximately 145.8/s |
| Representative image create plus owner download | 984,048-byte PNG in 1115/1014/378 ms, 3,147,775-byte PNG in 1191/1948/806 ms |
| ECS metric maxima, Reports | 100% CPU, 21.22% memory |
| ECS metric maxima, Identity | 100% CPU, 29.10% memory |

The load measurements are synthetic, not sizing targets. Resource peaks
include startup and workload across the sampled window. The first attempt
to create the JWT authorizer failed until discovery was reachable.
The old VPC Link's SG could only egress to the existing QA ALB, so the
pilot provisioned its own narrowly scoped VPC Link. Reports' first
startup revision had a Windows CRLF in a shell heredoc. Normalizing
to LF fixed it without rebuilding the ECR image.

Academy returned an explicit SCP AccessDenied for
s3:GetBucketObjectLockConfiguration (HTTP 403 while reading
GetObjectLockConfiguration) on the disposable bucket. The caller cannot
manage the bucket resource through that provider refresh path. The pilot
used supported direct S3 ownership, public access block, TLS-only policy
and delete operations, with the surrounding infrastructure in Terraform.
A permanent Terraform-managed bucket requires the Academy administrator
to allow the read or an approved independently managed bucket.

## Definitive rollout sequence

1. Review a plan for either an Academy-approved prefix-scoped native
   task IAM role, or two private broker nodes in separate AZs behind
   an internal TCP load balancer preserving mTLS. Document and obtain
   explicit approval for broad LabRole at the host if choosing the
   intermediary. Keep IMDSv2, the worker cgroup boundary and scoped
   STS deny policy. Enforce exact private DNS, dedicated service PKI,
   audited short-lived client renewal and trust overlap, no AWS
   credentials in Fargate, and a load / node outage acceptance gate.
2. Capture current QA EC2 digests, route and target rules, service-specific
   RDS activation metadata, schema/data fingerprints, current outbox and
   Kafka offsets, and an RDS recovery snapshot. Establish rollback
   baseline and operator controls. All infrastructure and service
   changes require separate review and QA promotion approval.
3. Deploy Identity to a private IP target group first. Use the same
   RDS identity database, issuer, clients and signing keys. Reconcile
   live policy in place, preserve PostgreSQL verified TLS, and validate
   PKCE, rotation and cross-replica flows. Treat EC2 and ECS Keycloak
   cluster coexistence as a separately reviewed step. If cluster/version
   compatibility is uncertain, drain old writers before directing
   existing traffic to ECS. Retain the EC2 rollback path.
4. Deploy Reports independently from an immutable tested digest.
   Maintain Flyway off until schema compatibility is approved.
   Preserve current S3 keys and RDS records. Turn off duplicate publishers
   and consumers. Validate authenticated and public report/photo paths
   on the approved origin, then shift isolated/canary weights to ECS
   via the internal ALB and verified VPC Link. Validate JWT at the
   definitive issuer and backend ownership before expanding traffic.
5. Observe service health, stage/alarm failures, saturation, pool limits,
   S3 errors and expiry of minted links during the soak period. Reconcile
   the eight pending outbox events and consumer offsets before separate
   approval to enable integration. Detach/park obsolete application
   compute only after the rollback window. Retain the data EC2, old
   PostgreSQL in NOLOGIN, EBS, RDS and backups.
6. For application rollback, stop new ECS writers and restore previous
   target weights/immutable EC2 digest on the same RDS database if the
   schema remains compatible. If schema or data changed incompatibly,
   freeze writes and use a verified RDS recovery or reconciliation.
   Never enable the obsolete PostgreSQL roles as a compute rollback.

Two Linux/x86 Fargate replicas per service at 0.5 vCPU/2 GB are about
USD 85/month at 730 hours, before IPs or traffic. A native dedicated
role adds no broker compute. Two t3.medium brokers with gp3 add about
USD 66/month and an internal NLB adds USD 16.43/month before capacity
units, giving about USD 167/month base including the four tasks.
These estimates exclude the already active RDS/ALB baseline, ECR,
logs, S3, transfer, PKI, NAT/endpoints, Academy credits and possible
task size increases. The isolated single-node proof does not validate HA.
The pilot was short-lived and estimated at roughly USD 0.15–0.30 before
Academy credits. No cost allocation bill has been verified.

## HM-37

Keep the independent Terraform roots and acceptance scripts under
infrastructure/terraform/pilots and tests/poc/hm36-s3-broker. Use Nx
affected to select unit, functional and E2E gates per project and use
the existing k6 listings/photo workloads against an explicitly scoped
isolated environment. Publish immutable separate ECR digests, validate
task definitions omit application LabRole, and promote only tested
revisions. Organize review into infrastructure, Identity, Reports and
shared deployment tooling. This block did not modify the workflow or
branch strategy.

References: [Keycloak JDBC discovery](https://www.keycloak.org/server/caching),
[Fargate](https://aws.amazon.com/fargate/pricing/),
[RDS PostgreSQL](https://aws.amazon.com/rds/postgresql/pricing/),
[ELB](https://aws.amazon.com/elasticloadbalancing/pricing/).

## 2026-12-11 Reports cutover checkpoint

- The failover acceptance recorded 463/463 exact reads, zero failures and no observed interruption. Same-task CSR renewal and the live Identity ECS acceptance remain closed.
- ECR maps the active Reports digest sha256:8ab55d2e4ce92dc6c14ffd8b41637964e7d039c0a4b04b43c6142ed147d65438 to source df6182fed0f79a24bf3be5f9e51b4df7949d7b4f. QA RDS has Flyway V1–V3 and no breed column. scripts/stage-reports-v3-broker.py stages the minimal bridge from that revision; 25 Maven tests passed, including seven PostgreSQL functional tests and three broker tests.
- The QA broker scope permits only huellamap-reports-qa-485209667102 under report-images/. The bucket owner was verified. The scoped broker has not been deployed against real objects.
- The Reports activation marker is ec2. SSM invocation f1e17a45-9bc2-4b3a-b011-fedadd9821ed confirmed host protection was installed with Reports still active on EC2. Live routing, database connections and object storage were not switched.
- Cutover remains NO-GO until the packaged V3 image passes authenticated isolated integration with the CSR sidecar and TLS, the permanent HA broker and canonical routes have a verified plan, and replacement-host fencing plus rollback are demonstrated. Preserve the eight pending outbox events and leave Flyway upgrades and n8n delivery paused.

The V3 Docker build completed locally as hm36-reports-v3:local. The deployment regression suite passed. The reviewed targeted Terraform apply completed with 0 additions, 2 in-place changes and 0 deletions. ASG now selects Launch Template v10. Instance i-03adccb449f750b43 remained InService and Healthy. Verified HTTPS returned 200 for public Reports, Keycloak discovery and the existing API Gateway pilot listing, and 401 for an anonymous request to the protected pilot route. No maintenance window or Reports traffic switch began.

## 2026-12-11 packaged V3 acceptance execution

- Published the retained local amd64 build from df6182fed0f79a24bf3be5f9e51b4df7949d7b4f to the immutable QA ECR repository as huellamap/reports-service:hm36-v3-df6182f-fd6bdada. The OCI index digest is sha256:fd6bdada2472b5aeae0089e7bce300070eb2d228487d46bc25a9baafcb4033d4 and the linux/amd64 manifest is sha256:6b98f394de376548ff31632d4e5d5bb69677cf2aa8aa13af14f1333b8cc9bfb2. The index also contains the BuildKit attestation manifest. The staged changes are the broker adapter, conditional storage selection, bounded idempotent reads and storage exception mapping. CSR uses the separately validated sidecar digest sha256:8a7c0709b6d84fef7a23ca666dc7169838ebc4b44d9bf643c927aeb60e61921d. Both immutable digests were mirrored in the isolated pilot ECR repository.
- A verified-TLS read-only witness on the live EC2 Reports connection recorded successful Flyway versions 1,2,3, no breed column and eight unpublished outbox rows. Kafka returned that reports-n8n-adapter does not exist, so no committed offsets were available for that group. No offsets were changed.
- The isolated foundation is tracked by the local Terraform state under TEMP/hm36-ha-plan. The only new RDS instance is hm36-full-acceptance. The temporary intermediaries are i-060c33470d56ec94a and i-0d78e6d95602b6b02. Both synthetic CSR bootstrap commands succeeded. The isolated RDS role/database and PostGIS extension were initialized over verified TLS. Synthetic secret and bucket cleanup inventory is under TEMP/hm36-v3-live-acceptance/csr-resources.jsonl. The isolated service Terraform state and reports-v3-workload plans are under TEMP/hm36-ha-workload. Clean up workload before foundation and remove only resources listed in this execution's synthetic inventory.
- Live Reports remains on EC2 with the original digest and activation marker ec2. Live routes, RDS migration settings, Identity ECS and automation delivery were left unchanged.

### Packaged artifact result

The final isolated task ran the published V3 digest with Flyway disabled and the broker selected through HUELLAMAP_STORAGE_PROVIDER=broker. The earlier pilot input only set REPORTS_STORAGE_PROVIDER and fell back to direct S3, returning HTTP 500. The isolated task template now sets both selectors. A fresh disposable database was bootstrapped with PostGIS, then the artifact applied exactly SQL versions 1,2,3. The read-only witness found no breed column, three reports and three corresponding images after three intentional successful creates.

Both the initial and renewed authenticated probes passed against the same task fee08ec42fb94e9a8341dfbccd870253. After both isolated brokers trusted only the renewal CA, the task could still upload and return an exact image, deny non-owner and anonymous image access, and serve authenticated owner listings. Failover produced 209/209 exact reads in phase A and 656/657 in phase B. The sole error was HTTP 500, with observed recovery of 0.217 seconds. Combined error rate was 0.115 percent, with no mismatched successful reads and no duplicate writes in the three-record witness.

The permanent capability plan failed at module.reports_ecs[0].terraform_data.guard. The canonical application mode requires separate same-account roles and rejects LabRole. The accepted isolated architecture uses LabRole only as execution role and has no task role. A canonical broker mode must wire the existing approved HA components, CSR sidecar, scoped live S3, service-specific secret references, both Reports routes and a single-writer rollback test before applying a live plan. The canonical baseline plan also retained one unrelated parked Identity pilot task-definition replacement and its service update. Neither plan was applied. A read-only HeadObject against the live S3 Reports prefix returned AES256. This verified existing object metadata under the QA caller, not permanent broker access. No live maintenance window began.

The precise outage-only windows were 108/108 exact reads with zero errors for A, and 105/106 exact reads with one HTTP 500 for B (0.943 percent errors and 0.217 seconds observed recovery). The current host separately confirmed the original Reports digest still running, the historical Identity route reserved and the Reports socket inactive while its compute marker is ec2. Launch Template v10 is the default. The verified live baseline returned 200 for the public listing, Keycloak discovery and the API Gateway pilot listing, and 401 for unauthenticated access to the protected pilot route. A live activation or rollback was not attempted.

The pilot workload removal completed with 20 deletions. The synthetic bucket was deleted and seven temporary SSM parameters were removed. Foundation removal is tracked by reports-v3-foundation-cleanup.tfplan and its apply log under TEMP/hm36-ha-plan.

Cleanup completed. The isolated workload and foundation Terraform applies each removed 20 resources. The disposable RDS instance returns DBInstanceNotFound. Live Reports remains pinned to the original EC2 image, both QA ALBs retain healthy application targets, live RDS is available and live Identity has one running ECS task. The candidate digest remains in the canonical immutable ECR repository. This execution is NO-GO for live Reports promotion under the current canonical configuration.

## Canonical QA production-path preparation

- Terraform now has a QA-only intermediary mode with LabRole as execution role, no application task role, a pinned CSR sidecar, service-scoped SSM references, RDS verify-full, and Flyway and automation disabled. Native S3 application mode retains its separate same-account role requirement and LabRole rejection. Nine module tests passed.
- The permanent intermediary foundation apply created 13 resources and changed or destroyed none. The private TCP NLB huellamap-qa-reports-broker has two healthy EC2 targets in separate AZs. Each host used its dedicated IMDSv2 credential process to obtain the policy-restricted STS session. Both could HEAD the same existing image without modifying it. Both were denied an out-of-prefix HEAD, bucket listing and an unrelated EC2 call. The receiver and issuer run under separate local identities.
- The parked service apply created 19 resources and changed or destroyed none. The canonical Reports service is huellamap-qa-reports/reports at desired count zero. Both existing listeners forward only a non-business parked probe path to the new target groups. Production paths continue using EC2. The separate synthetic service and its existing listener were preserved. The listener Terraform address was moved without an AWS resource change.
- A nonwriting ECS witness with the canonical task definition established verified TLS to the live RDS database and reported TLS=true, OUTBOX_PENDING=8, FLYWAY=1,2,3. The Reports witness exited 0, and ECS stopped the task. The immutable Reports and CSR images are retained in QA ECR.
- The canonical activation guard rejected desired count one while the durable compute marker was ec2. On the current healthy Launch Template v10 ASG replacement i-05772cbb4764edf23, the production fence unit shape blocked a legacy Docker bind on a disposable port and restored it after release without stopping Reports. The real port and marker have not been switched.
- The full canonical plan shows only the existing parked Identity pilot task-definition replacement and corresponding service update. The public Reports listing and current API Gateway listing returned 200, and the protected API Gateway endpoint returned 401 without a token. No production route or schema change has begun.
- Complete a read-only login for two authorized QA accounts before maintenance. Hold the EC2 deployment lock, confirm the original Reports digest and RDS override, stop the container, reserve its production port and publish the ecs marker. Reconfirm the stopped state and socket before applying desired count one with forwarding parked. Wait for both target groups to become healthy, then apply only the two route changes. Rollback requires scaling ECS to zero and confirming all tasks stopped before setting ec2, releasing the port, and restarting the existing pinned RDS-configured container. Restore the two routes to their EC2 fallback and verify readiness.
- Broker bootstrap certificates have finite validity. Replace the bootstrap PKCS12 and the broker TLS bundles before expiration. The sidecar renews each running task identity independently. Newly scheduled tasks still need a currently valid bootstrap certificate from SSM.

The additional read-only Fargate probe fetched an existing live QA object through the private NLB over verified mTLS. The returned bytes matched the stored object length and the task exited 0 without starting Reports or writing RDS or S3. The tenant account preflight was attempted with both locally encrypted credential files. The web callback port was occupied, so the runner retried using the registered desktop loopback callback. Keycloak rejected the first account's username or password. No EC2 stop, marker update or route change occurred. Confirm both real QA login identities before resuming maintenance.

## QA recovery 2026-12-11

STS confirmed QA account 485209667102. ECS huellamap-qa-reports/reports was at 0 desired, running and pending. Revision 1 matched the accepted fd6bdada digest, with LabRole for execution and no task role. huellamap-qa-identity was 1/1 with rollout COMPLETED. The desktop read-only preflight exited 1 with "Keycloak rejected the username or password." No maintenance, route change, apply, or outbox delivery occurred during recovery. Revalidate both distinct QA identities before following the maintenance sequence above. The previous outbox count was not remeasured.

### Authenticated preflight retry

Account A passed Authorization Code with PKCE and access-token signature and audience validation using the registered desktop loopback callback. The runner used Git for Windows OpenSSL. Keycloak rejected account B's username or password. The two-account preflight remains blocked, and no maintenance, compute marker change or route switch was attempted.

Rechecked both protected credential files. Account A passed PKCE and JWT validation. Keycloak again rejected account B. No QA cutover or route change was attempted.

## QA Reports cutover completed

Both disposable users passed preflight Authorization Code with PKCE and JWT verification. The first maintenance attempt rolled back before ECS activation when the Windows runner could not encode Terraform log output. The next attempt rolled back when the public route returned 502 immediately after the listener rule change. CloudWatch attributed that 502 to the old EC2 target group and recorded no corresponding Reports ECS target error. Both rollbacks restored the original EC2 service and route behavior.

The successful attempt stopped the pinned EC2 Reports container under the deployment lock, held its socket, and set the durable compute marker to ecs. The Terraform activation applied only the Reports ECS service update and writer guard. After one task became healthy in both target groups, the routing apply updated only the two QA listener rules. The convergence gate observed two transient rounds on the old target followed by three consecutive rounds of HTTP 200 for the public listing and HTTP 401 for the anonymous protected endpoint through each entry point. The successful attempt took 195 seconds from maintenance start to authenticated validation.

The public QA route and API Gateway both returned the authenticated listings for two distinct subjects. Both accounts received HTTP 403 when accessing an existing image they did not own. The accounts did not own any test photos, so a positive owner-image test was not rerun against live QA. The previous isolated owner test and existing-image private mTLS witness remain recorded above. No test reports were created. The post-cutover read-only RDS task recorded verified TLS, Flyway 1,2,3 and eight unpublished outbox rows. SSM confirmed the EC2 container remains stopped and fenced. Identity has one running ECS task.

Canonical QA inputs now request one Reports ECS task and set forwarding on for both existing routes. The full canonical plan showed no Reports drift. It still shows the earlier parked Identity pilot task-definition replacement and service update. That plan was not applied.

Live independent scaling reached two healthy Reports targets on both load balancers in 132 seconds. Both listings returned HTTP 200 at two tasks. Reports returned to one healthy target on each load balancer. The Identity task ARN stayed identical throughout.

## Final closure

See the [deployed QA architecture and Sprint 2 handoff](hm-36-sprint-2-handoff.md) for the current production-path diagram, live scaling and rollback evidence, and integration requirements. Earlier NO-GO entries are historical checkpoints. The final live cutover for both services is complete.
