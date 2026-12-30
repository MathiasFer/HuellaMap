# HM-44 QA gateway integration

## Current evidence and repository changes

The HM-36 post-cutover witness recorded live Identity and Reports on Fargate using private RDS. Public HTTPS reaches the public ALB. The frontend is served through its existing Nginx path. The execute-api `/pilot` stage already forwards Reports to the internal ALB through a VPC Link with TLS hostname verification. Identity discovery, token and account paths stay on the public `/auth` route and retain the canonical issuer. Evidence predates HM-44 and does not establish the present AWS state. [HM-36 handoff](hm-36-sprint-2-handoff.md)

```mermaid
flowchart LR
  Browser --> PublicALB["Existing public HTTPS ALB"]
  PublicALB --> Identity["Identity ECS /auth"]
  PublicALB --> Reports["Reports ECS"]
  PublicALB --> Frontend["Existing frontend"]
  Browser --> Gateway["Existing HTTP API /pilot"]
  Gateway -->|"Existing VPC Link and verified TLS"| Internal["Existing internal ALB"]
  Internal --> Reports
  Internal -->|"exact read rules, optional"| Search["Search ECS IP targets"]
  Internal -->|"exact read rules, optional"| Analytics["Analytics ECS IP targets"]
  Search --> RDS["Existing private RDS with separate DB roles"]
  Analytics --> RDS
  Search -->|"Verified HTTPS required"| ES["Private Elasticsearch"]
```

The current changes add optional services to the existing Reports ECS cluster. Each service has its own image digest, task definition, desired count, log group, security group and target group. There is one existing API, one VPC Link, one private integration, and no default or greedy projection route. ALB rules use priorities 250–254 on the private HTTPS listener. The existing Reports private rule uses priority 241. Rules admit GET and OPTIONS on exact contract paths. Verify unused priorities against the live listener during the separately authorized review.

| Entry and path | Methods | Gateway policy | Backend policy |
|---|---|---|---|
| Public ALB `/auth/*` | Existing OIDC and account methods | Existing public entry point | Keycloak PKCE, client redirects and session policy |
| HTTP API `/api/reports` and existing detail/public-photo paths | GET | Existing anonymous routes | Existing optional authentication and privacy |
| HTTP API protected Reports routes | GET, POST, PATCH as configured | Existing Reports audience JWT with profile scope | Existing roles, ownership and photo authorization |
| `/api/search/reports` | GET, OPTIONS | Anonymous GET, anonymous preflight | Public search, supplied bearer JWT still validated against search-service |
| `/api/analytics/reports/{dashboard,distribution,summary,trend}` | GET, OPTIONS | Dedicated analytics-service JWT and profile scope for GET, anonymous preflight | USER, ORGANIZATION or ADMIN for business reads. Privacy suppression remains in force |
| Analytics administrative quarantine, actuator, OpenAPI, Swagger and n8n | None at gateway | No matching route | Existing internal policies. Quarantine requires ADMIN |

The HTTP proxy retains the original path without the stage prefix. Query parameters, including repeated keys, and Authorization are not remapped. Backend responses retain their normal status and body. Gateway-generated errors have their own response contract. The integration retains a 30-second timeout and HTTP API has a 10 MB payload cap. Access logs contain request ID, templated route, status and response length, without bearer tokens or query strings. New routes inherit the existing stage throttles. No CORS override applies globally. The new services implement an explicit HTTPS origin allowlist with narrow GET preflight support. Same-origin Reports requests and existing frontend configuration are unaffected. Gateway-generated 401 and 429 responses may reach a cross-origin browser as CORS errors. Check this before committing to browser UI handling. [AWS private integrations](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-develop-integrations-private.html) [HTTP API quotas](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-quotas.html) [HTTP API CORS](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-cors.html)

Existing frontend and native clients keep their base URLs and default Reports scopes. Clients that use new routes should use the gateway stage URL for those routes and request the optional `search-service-audience` or `analytics-service-audience` Keycloak scope in a fresh PKCE flow. Audience alone grants no realm role. An ID token cannot carry those audiences from the new mappers. Terraform sets strict service audiences on the new tasks. Existing local default compatibility remains for development. Reconcile the two optional client scopes in the persistent QA realm with a supported admin interface before routing. Preserve existing defaults, issuer, clients, redirect URIs, keys and user sessions.

## Elasticsearch decision and cost

Reuse the existing private Elasticsearch host only if it has capacity and a verified HTTPS endpoint, with a dedicated account limited to the Search aliases and index namespace. The repository currently configures that host with HTTP TLS disabled. The bootstrap Search role still covers the broader huellamap-* pattern. Provision or restrict the QA credential to the dedicated Search namespace before enabling Search. HM-44 deliberately blocks an HTTP configuration for new Search tasks. Confirm the actual deployment and establish trusted HTTPS separately. For a private CA, ship its verified trust chain in the Search image and retain hostname verification. Keep the host and EBS data private. Avoid a second persistent compute design or managed search cluster for this QA integration.

At 730 hours in us-east-1, two Linux/x86 tasks at 0.5 vCPU and 2 GiB cost approximately USD 42.53 monthly for Fargate. Two public IPv4 addresses add about USD 7.30. The baseline estimate is USD 49.83 before CloudWatch, API requests, incremental ALB usage, data transfer, and any RDS or Elasticsearch capacity increase. Elasticsearch has no incremental compute line if existing capacity suffices. If the private host cannot meet TLS, memory, disk and latency requirements, leave Search disabled and reassess the cost of a private replacement before provisioning. [AWS Fargate pricing](https://aws.amazon.com/fargate/pricing/) [AWS IPv4 pricing](https://aws.amazon.com/vpc/pricing/)

## Public IPv4 decision

The proposed tasks need public IPv4 for outbound access under the current Terraform networking. Public subnets have an internet gateway route. The repository defines no NAT gateway or interface endpoint set for ECR, SSM and CloudWatch Logs. The optional S3 gateway endpoint does not cover those services. The issuer's public HTTPS JWKS also needs a reachable egress route. These addresses serve outbound connectivity. The API Gateway and ALB send inbound traffic to private target IPs, and the task security group admits port 8080 only from the internal ALB.

Private-subnet tasks could omit public IPv4 with working NAT or the necessary private AWS endpoints plus verified reachability to the issuer. Keep the existing QA pattern for HM-44 and reassess egress separately if network capabilities change. [AWS ECS outbound networking](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/networking-outbound.html)

## Deployment checklist and rollback

1. For an authorized QA window only, record HTTP API, VPC Link, listener, active task digests and target health. Capture baseline status for public OIDC discovery/JWKS, public Reports, anonymous protected Reports and authorized Reports. Confirm Academy role, subnet headroom, and ability to add private listener and security group rules. The current work performed no live discovery or mutation.
2. Provision isolated `search` and `analytics` databases and roles on existing RDS. Grant only necessary database and migration access. Publish immutable images and retain a release tag so ECR lifecycle rules preserve the approved digest. Build with a reviewed regional RDS bundle hash using Docker build arguments `RDS_CA_REGION` and `RDS_CA_SHA256`. RDS startup uses `verify-full`. Provision the Analytics ECR repository through the existing ECR map before publishing its digest. Preserve all existing repository keys and settings when editing that map.
3. Use service-specific SSM references and an approved ECS execution role for image pull, logs and secret injection. Applications get no task role. Tasks use the established Academy-compatible public-subnet egress pattern with no public application ingress. The security group admits port 8080 only from the internal ALB. The private ALB to task hop uses HTTP within that boundary. RDS, Kafka and Elasticsearch use narrow destination security-group rules. The existing Kafka transport policy is retained.
4. Start from the [illustrative QA inputs](../infrastructure/terraform/environments/qa/projection-ecs.tfvars.example). Keep `expose=false` and verify target readiness and real verified TLS. The tasks keep Kafka consumers disabled. Apply any data seeding or consumer activation only through an approved separate process. Reconcile the audience mappers without importing the persistent realm. Ensure stage credentials, database isolation and the intended frontend origin all work before opening routes.
5. In HM-37, review a QA plan for only scope-approved additions. Existing parked Identity pilot drift belongs to its dedicated issue. Stage ECS health first and use a second reviewed operation to set each `expose=true`. With auto-deploy, routes may become available quickly. Leave PROD environment inputs unchanged.
6. Run the acceptance checks below. If any mandatory check fails, set the relevant `expose=false` first. Confirm new routes are absent and existing routes still pass. Restore the prior pinned digest or scale the affected service to zero in a later reviewed operation. Retain the existing cluster, ALBs, databases, Elasticsearch data and Reports deployment. Roll back any unused optional realm scope only through a separately reviewed change.

### Required QA acceptance

| Check | Expected evidence |
|---|---|
| Existing routes | Canonical discovery/JWKS still 200. Public Reports 200, anonymous protected Reports 401, authorized protected Reports 200 with original schema. |
| Search | Anonymous 200. Valid Search token 200. Bad, expired or Reports-only token 401. Verify repeated filters and pagination through an authorized synthetic fixture and compare the actual backend result. |
| Analytics | Missing, expired, wrong-audience and ID tokens rejected. Correct audience without a role yields 403. USER, ORGANIZATION and ADMIN get 200, with small cohorts suppressed. Check invalid input returns the upstream error contract and status. |
| CORS | Allowed origin and Authorization preflight succeeds. Unapproved origin and POST preflight are denied. Verify actual browser visibility of success and failures, including gateway-generated errors. |
| Isolation | Unsupported methods, admin quarantine, actuator, n8n and direct task port have no public route. Internal ADMIN quarantine authorization remains enforced. |
| Resilience and throttle | Run a bounded, approved burst for each new read route and observe 429 with recovery. Verify no change to existing availability. Confirm gateway HTTPS integration, path rewriting and token forwarding from actual responses and sanitized logs. |

## Delivery layout

Suggested commits are infrastructure and mocked tests, Keycloak audience scopes and tests, service CORS and image packaging, then QA inputs and runbook. Local checks use `terraform init -backend=false`, `terraform validate`, provider-mocked module tests, and Maven/Kafka Testcontainers service checks. The default remains disabled and no Terraform plan against real state is needed for these checks.
