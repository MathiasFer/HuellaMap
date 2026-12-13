# HM-36 Private Amazon S3 access for Reports on Fargate

## Decision and evidence

- Native ECS task identity is the preferred design when Academy supplies a scoped task role and authorizes passing it to ECS. Prior HM-36 probes recorded implicit denials for learner role creation/policy attachment. Current role enumeration found LabRole as the usable ECS task-trusting application role and no boundary or dedicated Reports role. Previous execution-role-only pilots verified image pull, SSM injection and logging. ECS does not expose execution-role credentials to application containers.
- Current IAM simulation again allowed broad S3 actions and unrelated SSM access for LabRole. Assigning it directly as taskRoleArn is unacceptable. A bucket policy, access point or VPC endpoint policy limits only S3 requests that traverse that control. It leaves the task's unrelated AWS permissions available.
- A disposable EC2 with LabInstanceProfile successfully self-assumed LabRole through STS using a 900-second inline session policy for GetObject, PutObject and DeleteObject under the test bucket's reports/ prefix. Under that session, a real S3 PUT outside the prefix and an SSM GetParameter request both returned AccessDenied. This demonstrates restriction of that derived session; the EC2 bootstrap identity remains broad and can request other sessions.
- Select a dedicated private EC2 intermediary with scoped STS operations as the Academy candidate. The Reports task uses LabRole only for ECS execution and receives no task role or AWS credentials. Native scoped identity remains the long-term option. Keep the current QA EC2/RDS deployment while the candidate is being qualified.

## Application and security contract

ObjectStorage provides put, get, signGet and delete. The current S3ObjectStorage uses report-images/<UUID>, SSE-S3, exact keys obtained from the report repository and GET presigning with private, no-store. ReportApplicationService owns report-to-image association, owner/Admin checks, consent and public report eligibility. It also caps public signature lifetime at 900 seconds and the report expiry. The new infrastructure adapter must preserve those semantics, existing keys, accepted file types, exception mappings and application logic.

The intermediary must accept only service mTLS certificates with the approved workload identity and key purpose, validate the server hostname, and enforce methods, size, content, key format, a fixed bucket and the existing report-images/ prefix. The broker's workload identity authorizes that storage namespace; ownership and public consent remain in Reports. The API must never allow a caller to supply a bucket, an upstream URL or AWS operation name. Use a separate credential bootstrap process or equivalent enforced IMDS isolation so the broker process cannot access the broad instance identity. Use a bounded rotating STS session. Add explicit session denies outside the approved operations and object ARN, review any S3 resource-policy grants to role sessions, and keep deployment and credential bootstrap access privileged. Do not attest least privilege for the host under LabRole.

Retain BucketOwnerEnforced, all four public-access blocks, enforced HTTPS and existing encryption on the live bucket. Presign only an existing object for GET, preserve private/no-store on the S3 response, cap the signed lifetime by both remaining credential life and 900 seconds, and keep signed URLs out of logs and durable stores. Consider an S3 signatureAge guard after compatibility testing. Browser/mobile downloads go directly to S3 over HTTPS without an application bearer token. Private downloads and uploads traverse the broker, with an extra network hop. A URL already issued is a transferable bearer capability until expiry or object deletion.

## Isolated test results

- QA 485209667102, us-east-1. Disposable host i-0db9e93c5e13d8fab, private bucket hm36-qa-storage-poc-485209667102-389540b1, SSE-S3, TLS-only policy, BucketOwnerEnforced, all public-access blocks and an S3 policy status of non-public. The test gateway bound only to loopback and used a synthetic certificate authority and image.
- Live SSM evidence: scoped STS 37d70921-3ab3-4b92-8b60-810b5a9f18f9. HTTP/S3 5e08c958-20dc-42bb-8dbb-c6da04760a15. Java port probe 88188573-1a4a-44ae-9410-3b1f0b1f7940.
- Passed upload, byte-equivalent download, deletion, GET URL, changed-signature request and real expiration rejection. The broker rejected duration 901, an unauthorized workload certificate, missing client certificate, and out-of-namespace request and signing paths.
- A Java client compiled against the real Reports ObjectStorage interface and PublicPhotoAccess record and ran all four methods via mTLS without AWS credentials. The signed URL returned the matching synthetic bytes directly from S3. The full Reports Spring runtime, Fargate-to-broker connectivity, CA rotation, failover, IAM compromise containment and representative load remain unverified. No application classes or AWS QA release deployments changed.
- The CLI-based proof measured 576 ms on upload and 560–563 ms on two downloads of a tiny synthetic image. These are individual observations with AWS CLI process startup and local transport. No percentile or production latency comparison is supported.
- The test bucket was empty, with zero versions/delete markers and no multipart uploads, and was deleted. Terraform destroyed only the temporary host and AWS verified its encrypted root volume was gone. Both live RDS activation markers remained version 1, public health and API Gateway returned 200, and both ECS pilots remained at zero.

The proof sources are under tests/poc/hm36-s3-broker. Run the Python harness on a disposable QA EC2 with LabInstanceProfile and HTTPS egress, passing a dedicated hm36-qa-storage-poc-485209667102-<8 hex> bucket and private certificate directory. The directory needs ca.crt, server.crt/key for localhost serverAuth, client.crt/key for the urn:huellamap:reports:poc clientAuth URI and wrong.crt/key for another clientAuth URI. Generate a fresh synthetic CA for each run. To include the Java check, compile StoragePortProbe.java with the repository ObjectStorage.java and PublicPhotoAccess.java, build an executable jar with StoragePortProbe as main and pass the jar as a third argument. Place client.p12 and trust.p12 in the certificate directory, both protected with the probe's synthetic-only password. This harness never runs against the live bucket.

## Migration sequence and costs

1. Obtain explicit approval for a permanent private broker and its residual Academy host-role risk. Establish dedicated IAM identity where the lab permits, IMDS isolation, audited certificate issuance and rotation, and separation from the current application/data hosts. Use TLS passthrough to the broker if using an internal NLB.
2. Add an opt-in HTTP infrastructure adapter behind ObjectStorage. Keep the native S3 adapter for the current EC2 release and for future scoped-role environments. Add tests for existing key and response contracts, expired signatures, rejected cross-namespace keys, payload limits and credential isolation.
3. Run the real Reports image with this adapter on one isolated Fargate task. Use synthetic data, VPC-private networking to the broker, no task role, and verified TLS. Prove startup, authenticated ownership, object operations, service-to-service mTLS, certificate rotation, load, and node failure. Keep Flyway coordination and event delivery paused.
4. For reviewed QA rollout, reuse RDS and the existing ALB/API Gateway. Use an immutable digest and an IP target group with a controlled traffic shift. Keep the EC2 backend available for rollback and confirm both releases can use the same RDS schema and S3 keys. Scale Reports and broker capacity separately. Monitor tail latency, request volume, heap/streaming, worker saturation, connection pool limits, STS capacity, retry behavior and AZ outages.

Direct native IAM adds no storage intermediary and offers the shortest path. Reusing the live EC2 app host adds little compute cost but reintroduces a shared failure and security boundary. A dedicated broker adds host maintenance, capacity and PKI. Two nodes across AZs plus private load balancing remove a single-node availability risk at higher cost.

The approximately seven-minute test cost an estimated USD 0.006 for the disposable t3.medium, 30 GiB gp3 and temporary IPv4, plus negligible S3 requests. Illustrative continuous us-east-1 rates for 730 hours are about USD 33 per Linux t3.medium with 30 GiB gp3 before IPv4, USD 16.43 for an internal NLB before NLCUs, and USD 21.27 for one Linux/x86 Reports task at 0.5 vCPU and 2 GB. Two brokers, one NLB and one Reports task are about USD 103/month before S3 operations/storage/transfer, endpoints/NAT, logs, certificates, cross-AZ traffic and Academy credits. These are incremental planning estimates, not bills or a sizing recommendation.

References: [ECS execution role](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task_execution_IAM_role.html), [IAM policy evaluation](https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies.html), [S3 presigning](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-presigned-url.html), [EC2](https://aws.amazon.com/ec2/instance-types/t3/), [EBS](https://aws.amazon.com/ebs/pricing/), [VPC](https://aws.amazon.com/vpc/pricing/), [NLB](https://aws.amazon.com/elasticloadbalancing/pricing/), [Fargate](https://aws.amazon.com/fargate/pricing/), [S3](https://aws.amazon.com/s3/pricing/).


## SDK intermediary follow-up (2026-12-09, QA)

Implemented the selectable Reports broker adapter, the isolated SDK-based
broker, separate credential acquisition and request-serving systemd units,
and a standalone Terraform ECS topology. The broker adapter is opt-in
through REPORTS_STORAGE_PROVIDER=broker. It uses separate PKCS#12 client
identity and trust paths, verifies the intermediary hostname and checks the
fixed signed S3 destination. The direct adapter remains the default. No
application business logic was changed. The standalone stack defaults to
zero tasks and refuses the live application and RDS security groups.
Its synthetic issuer, dedicated database and newly built digest are inputs.

The SDK proof ran on EC2 i-018fde35494c141ec with IMDSv2 required. The
credential process used the instance metadata provider explicitly and
published only a scoped STS session in an atomic, group-readable file. The
server ran as a separate non-root user. Its cgroup denied IMDS and startup
failed closed if the cgroup could reach that address. The broker neither
used the AWS default provider chain nor received unrestricted AWS
credentials. STS explicit denies rejected actual out-of-prefix GET, PUT and
DELETE and unrelated SSM access. The instance still held broad LabRole.

Approved client certificate worked and missing or incorrect identities were
rejected. Size enforcement, actual S3 mutation and byte-equivalent reads,
signed GET, private/no-store, actual expiration, and signature tampering
were tested. Both scoped STS and TLS certificate generation rotated with
eight successful concurrent 1 MiB PUT/GET/DELETE round trips and an unchanged
broker PID. A mismatched TLS keypair failed closed and the valid generation
returned without restarting. An expired STS generation returned HTTP 503
and a valid generation recovered without restarting. A deliberate service
stop rejected requests. An explicit restart returned readiness in 747 ms
and produced a total outage drill of 2.829 seconds. No redundant broker
deployment was made.

| Synthetic payload | Direct SDK median of four | Broker median of four |
|---|---:|---:|
| 1 MiB | 125.5 ms | 137 ms |
| 4 MiB | 153 ms | 179 ms |

The timed unit is PUT, GET and DELETE on local EC2 loopback. Four
observations per data point do not support capacity conclusions. The mixed
benchmark did not produce a usable systemd peak-memory metric, so throughput
and resource statistics for representative load were not verified. No
Fargate task CPU or memory metrics are available.

Maven verify passed 101 tests and the subsequent focused run passed all
three adapter tests, including that broker mode creates neither an S3Client
nor an S3Presigner. Terraform validated and three mocked tests passed on
the standalone pilot topology. The canonical QA plan reported no changes.

The complete Fargate pilot is pending. No Reports task or dedicated RDS
test database was provisioned in this block. The next isolated execution
must provision the dedicated database/security group and schema, synthetic
issuer, dedicated ECR digest, mTLS distribution/renewal path and private
broker listener. The stand-alone topology supplies the ECS service and
network integration once those inputs exist. Run authenticated Reports
creation and ownership/consent tests, then one-to-two-to-one on the same
synthetic dataset, and measure task-level utilization and broker redundancy.
Existing Reports offers owner-authorized image bytes and a consent-gated
public signed URL. Its API does not implement private presign, image
replacement or image deletion. Broker deletion was tested independently.
Treat new API operations as separate requirements before promising an
application-level acceptance result. ECS startup reads initialized pilot
PKCS#12 files, but distribution and rotation of that client material on
actual tasks has not been validated.

The EC2 test ran for about 14 minutes at an estimated USD 0.012 plus low
S3 usage. Removed i-018fde35494c141ec, its root volume, and the empty
hm36-qa-storage-poc-485209667102-c6d7c37d bucket. No pending objects or
versions, isolated ECS tasks, app credentials or database resources from
this run remain in AWS. Public QA, both ALB targets and API Gateway passed.
Verified original app digests, RDS verify-full settings, eight pending
outbox events, both source roles NOLOGIN, zero legacy sessions, both
activation markers at version 1, and both ECS pilot clusters at zero.

NO-GO for permanent deployment. The dedicated native task role remains
preferred when Academy enables it. The single broker adds an availability
and host-role boundary. Redundant brokers and a private load balancer
improve availability but increase cost and do not reduce base LabRole.
The approximate continuous configuration costs in the earlier decision
remain applicable: USD 21/month for one 0.5-vCPU/2-GB Reports task,
roughly USD 33/month for each dedicated t3.medium broker with 30 GiB
gp3, and USD 16.43/month for a private NLB before NLCUs. Excludes
S3, networking, PKI and credits. Use approval before adding permanent
components or accepting the base-role risk.
