# ADR 0010: Managed PostgreSQL persistence in Amazon RDS

## Decision

Use private Amazon RDS PostgreSQL 16 for HuellaMap. Start with a single QA
instance with independent Keycloak and Reports databases. Reports uses
PostGIS. Existing EC2 services and their PostgreSQL data remain the source
of truth until a reviewed cutover. Kafka, Elasticsearch and n8n stay on the
existing data host.

QA inventory found PostgreSQL 16.4, PostGIS 3.4.3, about 29 MiB in the two
logical databases, and 11 active/idle application sessions at sampling.
The source has 100 configured connections and PostgreSQL reported SSL off.
A memory sample showed about 76 MiB used by the container. Start with
db.t4g.small (2 GiB memory) and encrypted gp3 20 GiB to leave headroom for
two sets of pilot connection pools and backups. Revisit sizing with peak
connection and CPU credit metrics. Single-AZ is the initial QA tradeoff.
At approximately USD 0.032/hour for compute and USD 0.115/GiB-month for
storage, estimated recurring cost is about USD 25.66 per 730-hour month,
before managed secret, CPU surplus, excess backups, logs and transfer.

RDS uses the existing private subnets in two AZs, one dedicated security
group, verified TLS via rds.force_ssl and the official AWS trust bundle,
seven-day backups, KMS-backed storage encryption, deletion protection and
a required final snapshot. A Terraform lifecycle guard also protects the
instance. RDS manages the administrator password in Secrets Manager.
Application passwords are independent SecureString references scoped by
environment, purpose and service. Only the bootstrap runner reads the
administrator secret. Use SQL-level revoke/grant to isolate logical
databases. Keycloak and Flyway require DDL, so initially give each isolated
service owner rights in its own database only. Assess a distinct Flyway
migration credential and reduced Reports runtime grants before cutover.

## Rehearsal gates

Use the RDS endpoint DNS hostname with the official us-east-1 CA bundle,
sslmode=verify-full and bounded timeouts. The JDBC CA file applies only to
PostgreSQL connections. Existing JVM public roots and the private n8n CA
remain in use for their existing HTTP clients. Never use the RDS IP as the
connection hostname.

1. Initialize disposable keycloak_pilot and reports_pilot. The bootstrap
   verifies the account and managed instance, creates only missing
   scoped credentials, installs PostGIS as administrator and tests TLS,
   cross-database isolation and ordinary roles.
2. Initialize keycloak_rehearsal and reports_rehearsal separately. Use a
   reviewed restricted transfer path for source dumps. Get PostgreSQL 16
   archives using pg_dump --format=custom --no-owner --no-acl against
   source localhost on the data host. Use an exported per-database
   snapshot for exact comparison counts during an online rehearsal.
   Stream backup data through a secure channel or encrypt the archives
   before writing them, with restricted permissions and a short lifetime.
   Do not include business rows, signing keys or dumps in SSM output.
3. Install compatible extensions with the target administrator first.
   Inspect each pg_restore --list TOC, omit already installed extension
   entries/comments and review extension-owned spatial_ref_sys entries.
   Preserve custom reference rows if present. Restore as the logical
   database owner with --no-owner --no-acl --exit-on-error
   --single-transaction. Validate actual table counts, constraints,
   indexes and sequences and compare selected business identifiers and
   spatial checks inside the restricted runner. Do not print those
   identifiers or any user data from the runner.
4. For Identity, verify users, realm/client settings, signing key IDs,
   OIDC/PKCE and token rotation on a disposable HTTPS endpoint. For Reports,
   verify Flyway history, report identifiers, PostGIS geometries, image
   metadata and unchanged S3 object references, outbox and failed-event
   records. Keep automation disabled when restoring real event records.
   Complete a synthetic workload test before measuring multi-replica
   capacity. Keep Reports on shared isolated test storage until scoped
   AWS S3 access is available.
5. Record counts and timing without data values. Keep rehearsals disconnected
   from real service routes. Confirm replacement-task readiness and the
   database connection budget before horizontal scaling. A stable private
   issuer and private discovery (for example, a reviewed ALB listener with
   a verified hostname) still need approval. No dependency on denied Cloud
   Map permissions. Keycloak jdbc-ping requires a tested cache stack and
   SG-scoped node connectivity.

## Final write freeze and rollback

Take a source-consistent backup and target snapshot before migration.
Freeze writes at the existing application, including both service writers,
Flyway, outbox publishers and consumers. Drain active requests and verify
there are no remaining writers. Take the final PostgreSQL archives under the
freeze and repeat the verified restore into empty target application
databases. Confirm extension versions and migration history before starting
one validated task per service. Keep existing issuer and redirects, S3
objects and Kafka offsets. Update database connections one service at a
time only after approval and isolate the old writers until acceptance.
Record the exact pre-cutover task definitions, runtime parameters and
snapshot identifiers in approved operations storage.

Before new writes reach RDS, rollback by restoring the previous deployment
and its prior connection configuration while RDS stays isolated. After new
writes begin, freeze again and reconcile or reverse-migrate the RDS changes
using a tested procedure before routing writers back. Simply pointing
writers at old PostgreSQL would lose the post-cutover changes. Preserve
the existing PostgreSQL container and data for the entire rollback window.

## HM-37 interfaces

Use the canonical QA Terraform platform config for infrastructure reviews.
Service promotion must consume explicit service-level database parameters,
the verified RDS hostname and certificate chain, and immutable image digests.
Never run database provisioning or credential rotation automatically on a
normal image release. Apply reviewed schema migrations, with a compatible
backup, independently from service deployment. Check RDS health and TCP/TLS
readiness, then deploy the matching service only using a bounded wait.
Rollback points to a validated revision and must respect schema compatibility.

Database activation is a separate durable state, not part of an image
release. Each service has one SSM String parameter at
`/huellamap/qa/rds/activation/<service>` with schema 1, the purpose, the
logical database, the service SecureString path, the reviewed Compose
override, and the pinned us-east-1 CA URL and SHA-256. Absence means
inactive. A stale, unreadable or malformed marker aborts the release rather
than falling back to the previous database. `scripts/deploy-services.sh`
consults the marker after taking the deploy lock on every release and on
replacement-host boot, materializes the CA and override under the project's
private `.rds-runtime` directory, and exports only the matching
`HM36_RDS_<SERVICE>_DB_PASSWORD` and `HM36_RDS_<SERVICE>_CA_FILE` variables
to Compose. Publish or remove the marker only with
`scripts/activate-rds-ec2-runtime.py`; it validates the staged override and
RDS health and restarts nothing. This lets a planned cutover own activation
while routine image releases honor it without rotating credentials,
provisioning databases or changing connections.

Run scripts/provision-rds-databases.py --purpose pilot on a trusted authorized
QA VPC operator host with AWS CLI, Python, Docker and OpenSSL. Run with
--purpose rehearsal only for the disposable rehearsal databases. Script logs
contain status and extension version, not SQL, generated secrets or dumps.


## Validated QA deployment

The full reviewed creation plan added eleven resources and did not change
or destroy existing resources. RDS became available in about nine minutes.
It runs PostgreSQL 16.16 on db.t4g.small with encrypted 20 GiB gp3 storage,
private subnet selection in us-east-1a and us-east-1b, an in-sync parameter
group, deletion protection, and an active seven-day encrypted automated
backup window. PostGIS 3.4.6 passed an SRID 4326 query.

From the existing authorized application EC2 network, separate pilot and
rehearsal users connected to their own database and were denied peer
database access. Cleartext, bad hostname and untrusted-CA connections
were rejected. The data host was denied TCP 5432 before and after each
temporary rehearsal window. Terraform opened and removed only the two
SG-to-SG rules for that window. It never granted CIDR-based ingress.

The rehearsal examined both real sources using read-only exported
snapshots and custom pg_dump archives held only in memory. Keycloak
matched per-table counts, constraints, indexes, and sequence state. Reports
passed the same comparisons and selected content fingerprints including
report geometry, image metadata and Flyway history where present. The first
Reports restore rolled back. The retry omitted the redundant PostGIS
extension objects from the restore TOC and completed. The target databases
remain isolated. Validate the restored realm's full behavior and object
references in a reviewed dress rehearsal before cutover.

RDS reported a max_connections limit of 181. Early CloudWatch samples
recorded about 6 to 12 percent CPU, about 0.95 to 1.04 GiB freeable memory
and up to three sessions in the observed startup window. These are startup
samples rather than load capacity measurements. As a starting ceiling use
10 connections per Keycloak replica and 8 per Reports replica, so two of
each reserve at most 36 application connections plus operations and
migration headroom. Verify those settings, engine memory and session
behavior under an AWS multi-replica test before accepting that topology.

The opt-in ECS template retrieves the official CA via validated HTTPS into
a task-local volume and mounts it read-only for the JDBC client. It selects
only the service's pilot SecureString and the corresponding isolated RDS
database. The Identity pilot passed the actual PKCE and session lifecycle
probe with this configuration.

## Operational commands

Use the initialized platform backend, verified profile huellamap-qa and
the canonical environments/qa/env.tfvars in ordinary Terraform runs. For
the rehearsal only, add -var=postgres_rds_rehearsal_from_data_host=true,
save the full plan and inspect it with terraform show -json. The only
expected additions are the paired TCP 5432 security group rules labeled
rehearsal_data_host. Apply the reviewed plan, run both Python scripts
through SSM on the authorized QA data host, then review and apply the
canonical plan to remove those two rules. These flags coexist with any
explicit desired-count overlay currently active. Never apply the full
QA plan if it contains other pending changes.

~~~sh
python3 provision_rds_databases.py --purpose rehearsal
PYTHONDONTWRITEBYTECODE=1 python3 rehearse-rds-migration.py
# Failed, empty Reports target only:
PYTHONDONTWRITEBYTECODE=1 python3 rehearse-rds-migration.py --database reports
~~~

The bootstrap revokes PUBLIC CONNECT on postgres and template1, retains
administrative access, and checks that each service role has effective
CONNECT permission on exactly its assigned connectable database. The
management database and templates are outside service access.

The canonical QA configuration retains the RDS connection settings for
the parked pilots. To test, use a separate Terraform activation overlay
with use_rds=true and desired_count=1. Start Identity first and wait for
HEALTHY. Follow the real Fargate runbook to bind the ephemeral Identity
task address for the private issuer and to launch Reports. Discard that
address when parking. The Reports pilot configures only the temporary
Identity hosts entry, drops to the image's unprivileged app user before
starting Java, and leaves ordinary DNS resolution available to RDS.
Keep the canonical minor version synchronized with approved automatic
RDS maintenance updates.

## Final service and regression evidence

Both real ECS pilots exercised PostgreSQL 16.16 with verified TLS and
independent roles. Reports revision 7 became healthy around 70 seconds
after ECS task creation. Flyway applied all six migrations against
reports_pilot and the in-task E2E exited zero. It covered OIDC, two users,
multipart writes, ownership rejection, updates, closure, private media and
successful, unsigned, tampered and expired photo requests. The photo
backend was isolated SeaweedFS. No ECS role with broad AWS application
credentials was assigned. All four allowed logical database users passed
the effective connection isolation check.

Regression totals were 101 Maven tests, six realm configuration checks,
two RDS module tests, six prior ECS module tests and four HTTP API module
tests. PostgreSQL on EC2, Kafka, Elasticsearch and the n8n proxy remained
operational. The current public and Gateway routes stayed on the existing
application origin. Final cutover remains a separate reviewed operation.

For the final cutover operational gate, current rehearsal evidence and
approval requirements, see [QA RDS cutover](../hm-36-rds-qa-cutover.md).
