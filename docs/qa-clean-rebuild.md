# QA preservation and clean rebuild

Status: design decisions approved by the owner on 2026-12-14 (section 11). Nothing here has been implemented.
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
| 9 | Storage broker certificates and hosts | `provision-qa-reports-broker.py`. Server certificates expire 2027-01-10, CAs 2027-03-11 | Automated issue and renewal |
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
5. Keep one state per environment, in its own account. Share code, never state.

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

**Decision:** keep one VPC per environment, with Kafka as the integration hub. The system is event-driven;
it is not a network Hub-and-Spoke. Finish Kafka (items 1 and 2) instead of redesigning the network. Reconsider only if three or
more VPCs need shared services.

## 9. Approved topology

- Two load balancers at first, as proven today: a public one, and an internal one behind the HTTP API.
- Reports reaches photos only through the storage broker. No broad `LabRole` access for the application.
- The web runs in a small Fargate container behind the public load balancer. No EC2 group for the web.
- One data host for Kafka, Elasticsearch and n8n, with reduced memory to be tested.
- `db.t4g.micro` and everything stopped outside working sessions.

Estimated from list prices, not from billing: about USD 0.42 per hour running, against 0.49 today. Keeping
the broker (about 0.12) and the second load balancer (about 0.03) accounts for the difference from the
earlier 0.26 estimate. Stopping everything between sessions therefore matters more than the sizes.

ADR 0009 records that the HTTP API could not reach an internet-facing load balancer. Moving to a single
one needs a test first and is not planned.

## 10. Coordination with Codex

Reviewed: `7a754b9` (CI/CD optimization) and the uncommitted work in `maintenance/deployment-recovery`.

| Topic | Finding |
|---|---|
| Aligned | Empty backend for a new account, digests from the approved manifest, explicit dispatch of Deploy QA, Reports migration as a separate step |
| `qa_release_images`, `qa_require_release_images`, `qa_ecs_require_ec2_fence` | QA-specific. Use neutral names so PROD can share the modules |
| `compute_frontend_only` | Keeps an EC2 group only to serve the web. Acceptable as a transition, not as the target |
| `run-reports-ecs-task.py` | Accepts only a QA manifest. Parameterize it for PROD |
| Push trigger | `7a754b9` removes it, but `dev` and `qa` still have it. A merge to `qa` that includes that commit does not deploy; any earlier one does |
| Parked QA | Do not run the release, rollback or Deploy QA workflows while ECS is at 0 and RDS is stopped |

Suggested ownership: Codex takes sections 5 (items 1-10, 12 and 13) and 6. Claude takes branch policy,
incremental delivery and this document. Item 11 is open.

## 11. Decisions

Approved by the owner on 2026-12-14:

| # | Decision | Consequence |
|---|---|---|
| 1 | No network Hub-and-Spoke | One isolated VPC per environment (section 8) |
| 2 | Kafka is the integration hub | Finish its TLS, persistence and topics in code (section 5, items 1 and 2) |
| 3 | Two load balancers at first | No ingress redesign during the rebuild (section 9) |
| 4 | Photo access stays restricted | Keep the broker and automate its certificates (section 5, item 9) |
| 5 | Web on a small Fargate container | Needs an image, a service and a listener rule; `compute_frontend_only` becomes unnecessary |
| 6 | Same Terraform modules for QA and PROD, separate states | Section 6 |
| 7 | No pilot dependencies | Own cluster and neutral names before the pilots are dropped (section 6) |
| 8 | All 13 manual configurations automated | Section 5. The external DNS record stays outside the account and is verified by the bootstrap |
| 9 | The web container proxies `/api/search` and `/api/analytics` to the HTTP API | Same origin for the browser, the `Authorization` header passes through unchanged, and the upstream address is container configuration, so QA and PROD use the same web artifact |

Implementing the rebuild needs separate approval.

## 12. Remaining implementation

Base: `d3ae015` already provides the clean root for QA and PROD: network, two load balancers, ECR, RDS, photo bucket,
Identity, Reports, projections and HTTP API. Its tests use a mocked provider. Every task below stays offline: module tests
with QA and PROD inputs, no AWS access.

| Group | Task | Deliverable | Depends on | Section 5 items |
|---|---|---|---|---|
| A | A1 Storage broker | Module extracted from the pilot (two hosts, NLB), any account, certificate issue and renewal, renewer image, access limited to the photo prefix | `d3ae015` | 9 |
| A | A2 Data host | Module with Kafka (mTLS, ACLs, topic, persistent logs), Elasticsearch over HTTPS with its scoped user, and the n8n runtime and proxy; survives a restart | `d3ae015` | 1, 2, 4, 5 |
| A | A3 Web on Fargate | Image built from the tested web bundle, service, public default route. The container proxies `/api/search` and `/api/analytics` to the HTTP API | `d3ae015` | - |
| A | A4 Account prerequisites | State backend, roles, certificate, generated SSM secrets from one list, GitHub environments and variables | `d3ae015` | 8, 12, 13 |
| B | B1 Database bootstrap | One idempotent task: databases, roles, grants, PostGIS, n8n schema; then restore or migrate | A4, Flyway work | 6, 7 |
| B | B2 CI adapter | Release images passed to the clean root; account and names as inputs in workflow, plan and runtime checks; CI validates `clean-platform` | Rollback and Flyway merged (same files) | - |
| C | C1 Realm reconciliation | First administrator, client scopes including `search-service-audience`, redirect addresses | B1 | 11 |
| C | C2 n8n deployment | Workflow and credentials on PostgreSQL | A2, B1 | 10 |
| C | C3 Event activation (HM-47) | Separate switches for outbox, consumers and n8n; Reports producer TLS; backfill | A2, B2 | - |
| D | D1 Bootstrap runner | Runs section 7 in order, can be repeated, ends with a plan without changes | All above | - |
| D | D2 Pilot removal | Delete increments 48 and 49 and the 18080 listener | A1 | - |

A4 tools: `bootstrap/bootstrap.ps1` (state bucket), `scripts/bootstrap-secrets.py`, `scripts/bootstrap-github-environments.py`
and `clean-platform/certificate.tf`. Roles stay as inputs, because AWS Academy only offers `LabRole`. The clean root does
not accept it for Reports in PROD, which is still to be decided.

B2: `infrastructure/terraform/environments/targets.json` sets the account, stack and public host of each environment.
Moving QA to a new account means changing that file and adding `clean-platform.tfvars` and `clean-platform.backend.hcl`.
Still tied to the previous design: publishing the web to EC2 (A3), the n8n scripts (A2, C2) and a PROD version of the
Terraform release workflow.

A1 to A4 touch different directories and can run in parallel. Only `clean-platform` wiring is shared: one `.tf` file per
task avoids conflicts. The photo bucket (item 3) is already covered; versioning is still undecided.

Adding the web image changes the candidate and release evidence. Agree that contract with the promotion owner before A3
edits `candidate-images.py`, `candidate-evidence.py` or `release-evidence.py`.

## 13. Permissions in AWS Academy

QA and PROD both run in AWS Academy, in separate accounts. Academy does not allow creating roles, so the only role is
`LabRole`. The minimum supported setup is:

| Part | Configuration | What limits it |
|---|---|---|
| ECS execution | `LabRole`. In PROD only with `academy_lab_role = true` | Used by ECS to pull images, read secrets and write logs. Containers do not receive it |
| ECS tasks | No task role | Application containers have no AWS credentials |
| Storage broker | `LabInstanceProfile` on two private hosts | The broker gets a 15-minute session for the photo prefix only. Its service cannot reach the instance metadata |
| Database restore | Temporary private bucket | Short signed addresses only |
| Accounts | QA and PROD are different | A QA credential cannot reach PROD |

**Remaining risk:** Academy offers no way to separate permissions between hosts. Someone who takes full control of a
broker or data host gets `LabRole`, including the secrets of that environment. An account outside Academy, with one role
per service, removes it.

The scoped session was proven in the QA account (`docs/hm-36-s3-fargate-access.md`). Confirm it again in each new one.
