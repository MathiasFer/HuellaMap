# HM-36 Block 3B: Identity Fargate pilot

## IAM and service decisions

| Service | Execution role | Application role | Decision |
| --- | --- | --- | --- |
| Identity / Keycloak | LabRole in Academy QA for ECR pulls, explicit SSM injection, and CloudWatch Logs | Omit. The image runs Keycloak with PostgreSQL JDBC, with no AWS SDK integration, IAM database authentication, or AWS-backed provider configured. | Conditional go for the isolated pilot. Consider real QA only after runtime, database, TLS, OIDC and rollback validation. |
| Reports | LabRole can perform the same agent functions | A role trusted by ecs-tasks.amazonaws.com, scoped to the QA Reports bucket and prefix | No-go for the current real S3 workload in Academy. No suitable role was discovered. |

The AWS Academy account was verified as 485209667102 in us-east-1. IAM list-roles showed LabRole as the only role trusting ecs-tasks.amazonaws.com. The existing successful Reports synthetic task used LabRole as executionRoleArn and no taskRoleArn. This proves the lab has passed the role for that task, not that every future principal or task can do so. IAM simulations allowed ecr:GetAuthorizationToken, logs:PutLogEvents, kms:Decrypt and ssm:GetParameters. The SSM simulation allowed both the pilot password ARN and the unrelated n8n webhook secret ARN. No parameter values were read. A simulation does not prove effective KMS key policy or current caller session authorization for the new task.

LabRole credentials are delivered to the ECS agent, not to application containers. The pilot omits taskRoleArn, disables the SDK instance metadata provider, and aborts before starting Keycloak if a task credential URI or direct AWS credential variable is present. ECS Exec is disabled. Only two explicit synthetic SecureString ARNs under /huellamap/qa/identity-ecs-pilot are permitted by this Terraform configuration. This scopes injection, not LabRole itself. A principal able to register arbitrary task revisions and pass LabRole could select other secrets or assign it as a task role. Review task JSON, restrict deployment and PassRole authorization where the lab permits, and keep LabRole execution-only. The startup assertion still needs live execution.

References: [ECS task execution IAM role](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task_execution_IAM_role.html), [ECS task IAM role](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-iam-roles.html).

## Reports storage

S3ObjectStorage uses PutObject with SSE-S3 AES256, GetObject for private download and presigned GET redemption, and DeleteObject for cleanup. Give a dedicated role s3:PutObject, s3:GetObject and s3:DeleteObject on the QA reports bucket's report-images/* object ARN. The current adapter does not require ListBucket, bucket provisioning, ACL actions or KMS. If storage later uses SSE-KMS, review the exact key policy and operation-specific KMS grants separately. Presigning is local but requires credentials whose GetObject permission is evaluated when the browser redeems the URL.

StorageConfig uses AWS SDK for Java v2 DefaultCredentialsProvider for both the client and signer. In order, it checks Java properties, environment credentials, web identity, shared profiles, ECS container credentials and EC2 instance metadata. Without injected credentials or a task role, a Fargate container cannot use S3 or sign authorized URLs. S3 policies, endpoint policies and Access Points can further constrain an existing principal, but cannot give a no-role container an AWS identity or undo the non-S3 privileges of LabRole. An Academy-provided resource-scoped role is the preferred unblocker. A separately reviewed workload-identity broker could provide narrow short-lived credentials with its own trust controls. Neither broad task credentials nor embedded Academy access keys are acceptable.

## Network and cost

QA has public subnet default routes via an Internet Gateway. The isolated subnet route table has no default route, and the VPC has no NAT gateway or VPC endpoints. The pilot uses the existing two public subnets with a task public IPv4 address for outgoing HTTPS, no inbound SG rules, and a disposable PostgreSQL 16 sidecar on task loopback. Keycloak only listens on task loopback for its application port and uses the in-task health check. No existing data SG, target group, listener, VPC Link, API routes, n8n service or ASG changes.

A later private ingress step can use an IP target group reachable only from the internal ALB security group. Preserve existing listener rules and the VPC Link. Private subnets without Internet egress would need ECR API/DKR, CloudWatch Logs and SSM endpoints, plus an S3 gateway endpoint for ECR layers and a private mirror for the public PostgreSQL image. NAT or controlled Internet egress remains necessary for external endpoints such as Groq or public identity providers where applicable.

Approximate us-east-1 Linux/x86 On-Demand planning estimate: about USD 0.059/hour (about USD 42.94 per 730 hours) for 1 vCPU, 3 GiB, and one public IPv4 address, plus logs and data transfer. At zero tasks there is no Fargate or task IPv4 runtime cost. No additional ALB, NAT, or interface endpoints are included in the pilot. [Fargate pricing](https://aws.amazon.com/fargate/pricing/), [VPC pricing](https://aws.amazon.com/vpc/pricing/).

## Review, run and rollback

1. Verify the account with aws sts get-caller-identity --profile huellamap-qa --region us-east-1. Use the existing QA Terraform backend. Use the QA env.tfvars followed by identity-ecs-pilot.tfvars.example. For a running pilot, copy that overlay and set desired_count to 1. Plan with both variable files and save the plan. The only expected creations are the named ECS cluster, log group, security group, HTTPS egress rule, task definition and service. The baseline is disabled without the overlay.
2. Before starting one task, provision synthetic DB_PASSWORD and ADMIN_PASSWORD at the two exact SSM paths using the QA profile and trusted secret tooling. Use SecureString and the lab-approved SSM key. Do not pass plaintext on a command line or import parameter values into Terraform. Use a unique disposable password for each. Approve a saved plan before applying it.
3. Check service events and task health, then confirm CloudWatch contains the startup credential-absence marker and the Keycloak start marker. Verify both containers are healthy and that neither the service nor its task security group has public ingress. Treat the loopback issuer as a health-only bootstrap configuration. A private HTTPS endpoint and isolated realm/client with approved redirect URIs are needed for browser-based OIDC, PKCE, refresh and logout tests.
4. Park the pilot by planning and applying the same overlay with desired_count = 0. The disposable database is lost when the task stops. To remove pilot resources entirely, review a new plan without its overlay and remove only the two synthetic parameters after confirming no task uses them. Existing QA infrastructure and its secrets need no rollback.

## Real Identity migration gate

First validate the pilot, then test a single task against a separate database and database role on the existing PostgreSQL infrastructure. Authorize only task SG to data SG TCP 5432, verify PostgreSQL TLS and hostname trust, and maintain distinct database credentials and realms. Leave real QA sessions and issuer unchanged. Review the actual Keycloak versions, schema compatibility, backups and restore, deployment overlap, Infinispan/JGroups discovery and clustering, session and refresh behavior, trusted proxy headers, JWKS, redirect URIs and public origin TLS. Verify on isolated HTTPS ingress before cutover. Move traffic only with a reviewed plan. For a non-clustered cutover stop the old database writer before starting the replacement, retain the previous image and routing, and rehearse a rollback that accounts for schema changes and session compatibility. Keep Reports on EC2 while the task-role requirement is unresolved.

## Plan evidence

Both full QA plans (zero and one desired task) were inspected as JSON. Each
contains exactly six pilot creations, zero resource updates and zero deletions.
Refresh observed existing security group ingress/egress drift and a changed
data-instance public address and DNS; the plan records the data_public_ip
output delta without changing existing resources. No plan was applied.
Terraform formatting and validation passed. The startup guard passed a local
clean-environment check and rejected a synthetic ECS credential URI.
