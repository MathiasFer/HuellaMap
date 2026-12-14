# QA preservation and clean rebuild

Status: proposal, 2026-12-14. Nothing here has been implemented.
Source: read-only capture of live QA, release `qa-a3c8457152b5-49211302461-1` (commit `a3c8457`).

## 1. Goal

A fresh AWS account must reach the target architecture from Git alone: Terraform plus an automated
bootstrap. Backups hold business data, cryptographic keys and other values that cannot be reproduced.
They must never stand in for undocumented configuration.

- Fresh backend and empty state. The old state is for analysis only.
- Start directly on ECS Fargate and RDS. No EC2 Identity or Reports, no EC2 PostgreSQL, no SQLite n8n, no pilots.
- The same Terraform modules serve QA and PROD, with separate states and per-environment parameters.

## 2. Operational changes made on 2026-12-14

Approved by the owner to slow spending. Nothing was deleted.

| Time (UTC) | Change | Before | Now |
|---|---|---|---|
| 15:15:09 | `huellamap-qa-identity-fargate/huellamap-qa-identity` desired count | 1 | 0 |
| 15:15:09 | `huellamap-qa-reports/reports` desired count | 1 | 0 |
| 15:15:09 | `huellamap-qa-reports/huellamap-qa-search` desired count | 1 | 0 |
| 15:15:09 | `huellamap-qa-reports/huellamap-qa-analytics` desired count | 1 | 0 |
| 15:15:56 | RDS `huellamap-qa-postgres` | available | stopped |

All seven ECS services report 0 desired, running and pending tasks.

### What could start them again

| Trigger | Finding |
|---|---|
| ECS autoscaling | No scalable targets and no scheduled actions |
| EventBridge Scheduler | No schedules |
| EventBridge rules | Five. One is the ECS rule for EC2 capacity providers. Four appear to be Academy-managed and cannot be read (access denied) |
| GitHub Actions | No runs in progress at the time of the change |
| **AWS** | **Restarts the stopped database on 2026-12-21 at 15:22 UTC** |
| **Terraform** | **A direct apply sets the four services back to 1 task** |
| Application Auto Scaling Group | Still 1 instance. It does not start ECS tasks, but keeps retrying EC2 launches after the lab ends |

### Terraform drift

`terraform plan` now reports 0 to add, 4 to change, 0 to destroy: `desired_count` 0 -> 1 on the four
services. The database being stopped does not appear in the plan. The only other difference is the
data host public IP, which changes at every lab start.

Do not change `desired_count` in `env.tfvars` to hide this drift: `identity_qa_ecs` rejects 0 while
`forward_auth` is true. Leave it as a recorded, temporary difference.

By code reading, `check-qa-ecs-release-plan.py` rejects this drift and `verify-qa-runtime.py` requires
at least one task, so the protected release workflow fails closed while QA is parked.

To resume: start RDS, wait for `available`, set Identity to 1 and wait until healthy, then Reports,
Search and Analytics. Reapply Kafka mTLS before enabling any consumer (section 5).

## 3. Preservation record

Encrypted files are kept outside the repository. No secret or personal data is recorded here.

| Item | Verification |
|---|---|
| `keycloak`, `reports`, `n8n`, `search`, `analytics` databases | Restored to an offline PostgreSQL 16; row counts and data matched. Row counts were unchanged when the services were stopped |
| Report photos (6 objects) | Sizes matched |
| Terraform state (serial 85, 192 managed resources) | Size matched |
| 34 active SSM parameters | All read back. The n8n key decrypts its 3 stored credentials |
| Host, Kafka, Elasticsearch, broker and AWS configuration | Captured for analysis |
| Release images and web bundle | Match the sealed release |
| Reports certificate renewer image | Saved from ECR. It was not part of the release evidence |

RDS adds an internal `pg_attver` column option that standard PostgreSQL rejects. Remove those
`ALTER COLUMN ... SET` lines from the schema when restoring elsewhere.

## 4. Classification

| Group | Items | Action |
|---|---|---|
| Authoritative data | `keycloak`, `reports`, `n8n` databases; photos; Keycloak signing keys (inside the database); n8n encryption key | **Restore** |
| Rebuildable data | `search`, `analytics` (Flyway history and one Search index generation); empty Elasticsearch index; Kafka | **Recreate**, then backfill from Reports |
| Target infrastructure | Network, load balancing, ECS services, HTTP API, RDS, ECR, buckets | **Recreate** from Terraform |
| Account-specific values | Account ID (85 files), ARNs, network IDs, endpoints, AMI, registry, bucket names, certificate, DNS, passwords, private CAs | **Regenerate** |
| Legacy | EC2 PostgreSQL (all its report and user IDs exist in RDS), SQLite copies, EC2 activation markers | **Discard** |
| Pilots and rehearsals | Three parked ECS services, port 18080 listener, `*_pilot` and `*_rehearsal` databases and secrets | **Discard** |

Restored databases keep `flyway_schema_history`. Fresh databases run the full chain (Reports V1-V8,
Search V1-V2, Analytics V1-V2). Never edit the history or rerun applied migrations.

## 5. Manual configuration to codify

Terraform cannot see most of these because they live inside hosts, databases or other services.

| # | Configuration | Today | Needed |
|---|---|---|---|
| 1 | Kafka TLS listener, authorizer, ACLs, `reports.events` topic | `qa-kafka-mtls.sh`, run by hand. **Lost at the 14:29 UTC restart**, because the boot unit uses the base Compose file | Part of the data module and its bootstrap |
| 2 | Kafka persistence | `KAFKA_LOG_DIRS` missing in `modules/data/templates/compose.yaml.tftpl`; the mounted directory is empty | Set it, and test a restart |
| 3 | Photo bucket | Created by `provision-reports-service.ps1`; **not in Terraform state** | Terraform: AES256, TLS-only policy, owner enforced, public access blocked. Decide on versioning, which is off |
| 4 | TLS proxies for Elasticsearch (9201) and n8n (8443) | Host scripts | Bootstrap |
| 5 | Scoped Elasticsearch user and role | `provision-qa-search-tls.sh` | Bootstrap |
| 6 | RDS databases, roles, grants, PostGIS, n8n `automation` schema | Python scripts run on a host | One idempotent bootstrap task |
| 7 | Reports migrations | Service runs with Flyway disabled; V4-V8 were applied by a one-off task | Migration step before the service starts. Codex has one in progress |
| 8 | SSM secrets | Created by several scripts; names are scattered | Generate per environment from one declared list, without storing values in state |
| 9 | Storage broker certificates and hosts | `provision-qa-reports-broker.py`. Server certificates expire 2027-01-10, CAs 2027-03-11 | Automated issue and renewal, if the broker stays |
| 10 | n8n deployment, workflow and credentials | `deploy-n8n.sh` | Called by the bootstrap |
| 11 | Keycloak realm | Optional scopes added by script. **`search-service-audience` is in Git but missing in live QA** | Idempotent realm reconciliation after restore |
| 12 | ACM certificate and public DNS | Requested and validated by hand | Terraform certificate. The external DNS record stays a documented step |
| 13 | GitHub environments, variables and secrets | Set by hand | Declared list plus a setup script |

## 6. One set of modules for QA and PROD

Not possible today. These accept only QA, and most also pin its account ID:
`reports-ecs`, `reports-http-api`, and the RDS, Identity, projection and broker files of the platform stack.
PROD inputs still describe only the older EC2 topology.

Live services also depend on pilot resources: Identity requires `identity_ecs_pilot` and runs in its
cluster, and the HTTP API and internal load balancer are named `reports-pilot`. Removing the pilots as
they are would break Identity.

Required changes:

1. Replace hardcoded accounts with `expected_account_id`, keeping the account guard.
2. Give services their own cluster and neutral names; then drop pilots, EC2 fences and activation markers.
3. Use the same resources in both environments. Only sizes, counts, names, retention and protection differ.
4. Test each module offline with QA and PROD inputs.

## 7. Bootstrap order

1. State backend, then registry, network, buckets and secrets.
2. Publish the approved images and pin the new digests.
3. RDS, then databases and roles. Restore data or run migrations.
4. Data host: Kafka with mTLS, Elasticsearch, n8n.
5. Identity, realm reconciliation, then Reports, Search and Analytics.
6. Ingress, certificate and DNS.
7. Backfill, the four quality gates, and a restart test.

Done means: a second plan shows no changes, and a full stop and start needs no manual step.

## 8. Hub-and-Spoke assessment

**Network: no.** Each environment is one VPC in its own account (QA `10.10.0.0/16`, PROD `10.20.0.0/16`),
with no transit gateway, peering, shared VPC or NAT.

**Integration: partly, by design.** Reports publishes to Kafka, and Search, Analytics and the n8n
delivery each consume independently, so Kafka acts as the hub. In live QA it is not operating: Reports
events and both projection consumers are disabled. The HTTP API is a shared entry point, not an integration hub.

**Is a network hub justified? No.** No ticket or ADR reviewed asks for it. QA and PROD should stay
isolated, and there are no shared services or on-premises links to connect. A transit gateway with two
attachments would cost about USD 73 per month at list price (from memory, to be confirmed), more than a
whole Academy budget.

**Recommendation:** keep one VPC per environment and describe the system as event-driven with Kafka as
broker. Finish Kafka (items 1 and 2) instead of redesigning the network. Reconsider only if three or
more VPCs need shared services.

## 9. Minimum-cost topology

Estimates from list prices, not from billing: current QA about USD 0.49 per hour, proposed about 0.26.

- One data host for Kafka, Elasticsearch and n8n, with reduced memory to be tested.
- `db.t4g.micro`; four Fargate services; everything stopped outside working sessions.
- One load balancer instead of three, subject to the decisions below.

Two limits are already recorded in ADR 0009 and the code:

- The HTTP API could not reach an internet-facing ALB. Since HM-44 requires the gateway, a single load
  balancer means an internal one with the web and `/auth` also behind the gateway. That is untested.
- `reports-ecs` rejects `LabRole` as application role. Removing the storage broker needs an explicit exception.

## 10. Coordination with Codex

Reviewed: `7a754b9` (CI/CD optimization) and the uncommitted work in `maintenance/deployment-recovery`.

| Topic | Finding |
|---|---|
| Aligned | Empty backend for a new account, digests from the approved manifest, explicit dispatch of Deploy QA, Reports migration as a separate step |
| `qa_release_images`, `qa_require_release_images`, `qa_ecs_require_ec2_fence` | QA-specific. Use neutral names so PROD can share the modules |
| `compute_frontend_only` | Keeps an EC2 group only to serve the web. Acceptable as a transition, not as the target |
| `run-reports-ecs-task.py` | Accepts only a QA manifest. Parameterize it for PROD |
| Push trigger | `7a754b9` removes it, but `dev` and `qa` still have it: **merging to `qa` deploys until that commit lands** |
| Parked QA | Do not run the release, rollback or Deploy QA workflows while ECS is at 0 and RDS is stopped |

Suggested ownership: Codex takes sections 5 (items 1-10, 12 and 13) and 6. Claude takes branch policy,
incremental delivery and this document. Item 11 is open.

## 11. Open decisions

1. Ingress: gateway with one internal ALB (needs a test), or keep two ALBs (proven, about USD 0.03 per hour more).
2. Storage broker: keep it, or accept `LabRole` for Reports (saves about USD 0.12 per hour, broader access).
3. Web hosting: a small Fargate container is recommended.
