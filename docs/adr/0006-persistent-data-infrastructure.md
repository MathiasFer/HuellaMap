# ADR 0006: Persistent Data Infrastructure

- Status: Accepted
- Date: 2026-11-29
- Ticket: HM-21
- Related: HM-16 (networking and security groups), HM-17 (application load balancer),
  HM-18 (independent QA and production environments), HM-19 (Amazon ECR),
  HM-20 (compute and Auto Scaling), ADR 0001 (single codebase), ADR 0002 (load balancer),
  ADR 0004 (container registry), ADR 0005 (compute tier)

## Context

The three initial HuellaMap microservices (Identity Service / Keycloak, Reports Service,
and Search Service) require persistent data storage:
- Identity Service requires PostgreSQL for user credentials, sessions, and realms.
- Reports Service requires PostgreSQL with the PostGIS extension for spatial data queries.
- Search Service requires Elasticsearch for full-text and geo-spatial indexing.
- Asynchronous communication and event ingestion require Apache Kafka.

Both QA (account `485209667102`) and Production (account `911352156609`) operate within AWS
Academy accounts with the following constraints:
1. No NAT Gateway exists; outbound internet connectivity (for `dnf`, Docker images, and AWS APIs)
   requires a public IPv4 address or costly VPC endpoints.
2. AWS Academy enforces strict IAM boundaries: creating new IAM roles is blocked, and existing
   roles (`LabRole` / `LabInstanceProfile`) must be reused.
3. Managed database services (such as Amazon RDS Aurora, Amazon MSK, and OpenSearch Service)
   exceed AWS Academy budget limits and account quotas.
4. Deployment must be reproducible, functional, secure, and ready for future CI/CD automation.

## Decision

1. **One configurable dedicated data EC2 instance per environment.**
   Implemented in `infrastructure/terraform/modules/data`, called once per environment from
   `stacks/platform`. QA and PROD share the identical codebase. The instance runs On-Demand
   `t3.large` (2 vCPUs, 8 GiB RAM, `cpu_credits = "standard"`) with Amazon Linux 2023 x86_64,
   IMDSv2 enforced (`http_tokens = "required"`), and `LabInstanceProfile`. No Auto Scaling is
   applied to the data host to guarantee state persistence.

   The cloud-init user-data script is gzip-compressed and Base64-encoded with
   Terraform's `base64gzip` before being passed through `user_data_base64`.
   Amazon Linux 2023 cloud-init supports gzip-compressed user data and
   automatically decompresses it before processing the shell script. A
   lifecycle precondition limits the encoded payload to 21,848 Base64
   characters, equivalent to EC2's 16 KiB pre-Base64 user-data limit.

2. **Decoupled persistent gp3 EBS volume with `prevent_destroy`.**
   Data storage is separated from the host lifecycle via an independent 50 GiB gp3 encrypted
   EBS volume (`aws_ebs_volume.this`) attached via `aws_volume_attachment.this`. The volume
   has `lifecycle { prevent_destroy = true }`, guaranteeing that accidental Terraform destroys
   or instance replacements never destroy persistent data.

3. **Public subnet placement with private ingress only.**
   Due to the lack of NAT Gateways, the data instance is placed in `public_subnet_ids[0]`
   with a public IPv4 address exclusively for outbound internet traffic (container image
   pulls from Docker Hub/Elastic Registry, AL2023 package updates, and AWS SSM API calls).
   The existing `data` security group strictly denies all public inbound traffic. Inbound access
   is permitted exclusively from `app_security_group`:
   - PostgreSQL: TCP 5432
   - Apache Kafka: TCP 9092
   - Elasticsearch: TCP 9200
   Outbound HTTPS (TCP 443) to `0.0.0.0/0` is added to the data security group rule set.

4. **Stable private IP endpoint.**
   A stable private IPv4 address (`10.10.10.10` in QA, `10.20.10.10` in PROD) is assigned to
   the instance network interface. Application instances reach the data tier strictly via this
   private IP, avoiding DNS lookups and eliminating re-configuration when containers restart.

5. **Safe and idempotent storage mounting.**
   The cloud-init user data script (`templates/user-data.sh.tftpl`) waits up to 120 seconds for
   the EBS volume attachment, checks for an existing filesystem using `blkid`, `wipefs` and
   partition metadata, and formats with XFS only if the intended volume is confirmed blank.
   The XFS label is `hm-data` (within the 12-character limit). The mount point
   `/mnt/huellamap-data` is added to `/etc/fstab` using the volume UUID with `nofail` options.
   The PostgreSQL initialization script writes a completion marker only after all logical
   databases and PostGIS are configured. Compose waits for that marker and for all service
   healthchecks before systemd considers the data stack started, preventing a second
   concurrent database initialization during container bootstrap.

6. **Version-controlled Docker Compose stack.**
   The services run under the Docker Compose Specification (`templates/compose.yaml.tftpl`) with explicit,
   pinned image versions:
   - **PostgreSQL 16 with PostGIS 3.4** (`postgis/postgis:16-3.4`):
     Runs with container memory limit 1 GiB. Initializes logical databases and roles for
     `keycloak` and `reports`, and enables `postgis` on `reports` via an idempotent SQL script
     (`init-databases.sh`).
   - **Apache Kafka 3.9 in KRaft mode** (`apache/kafka:3.9.0`):
     Runs single-node KRaft without ZooKeeper (`KAFKA_PROCESS_ROLES=broker,controller`),
     memory limit 1.5 GiB, JVM heap 1 GiB, advertised listener on the stable private IP,
     and retention set to 168 hours / 2 GiB per partition.
   - **Elasticsearch 8.17** (`docker.elastic.co/elasticsearch/elasticsearch:8.17.3`):
     Runs in `discovery.type=single-node` mode with 3 GiB container memory limit, 1.5 GiB JVM
     heap (`-Xms1536m -Xmx1536m`), kernel setting `vm.max_map_count=262144`, and authentication
     enabled (`xpack.security.enabled=true`). Internal HTTP transport is enabled for microservice
     compatibility without requiring mutual TLS PKI distribution in the academic sandbox.
     Its authenticated health check allows 180 seconds of initial startup plus 12 retries
     (15-second interval, 10-second timeout) to tolerate cold starts. Compose waits up to
     600 seconds; systemd allows 900 seconds for the complete service start.

7. **Zero plaintext secrets with SSM Parameter Store.**
   Passwords are never stored in git, Terraform state, variables, or user-data scripts.
   All credentials reside in AWS Systems Manager Parameter Store as `SecureString` under
   `/huellamap/<environment>/data/*`:
   - `postgres/admin-password`
   - `postgres/keycloak-password`
   - `postgres/reports-password`
   - `elasticsearch/password`
   - `elasticsearch/search-password`
   At boot and service startup, `fetch-secrets.sh` retrieves the parameters using the EC2 instance's
   `LabInstanceProfile` and writes `/opt/huellamap/.env` (mode 0600). A provisioning script
   (`scripts/provision-data-secrets.ps1` and `.sh`) automates parameter creation.

8. **Systemd service supervision and log rotation.**
   A systemd unit `/etc/systemd/system/huellamap-data.service` manages container startup on boot.
   The pinned Docker Compose CLI plugin is v2.29.7, invoked only as `docker compose`.
   All invocations pass the stable project name `huellamap-<environment>-data` and the explicit
   `/opt/huellamap/compose.yaml` path. The Compose project, container names, networks, bind mounts,
   and persistent storage remain unchanged.
   Docker daemon uses `json-file` log rotation with `max-size: 10m` and `max-file: 3`.

9. **SSM Run Command for remote deployment and verification.**
   Automated verification and redeployment scripts (`scripts/verify-data-services.ps1`,
   `scripts/redeploy-data-services.sh`) allow CI/CD and operators to validate service health
   and rotate credentials remotely without opening SSH port 22.

## Resource Sizing & Memory Budget

Total memory on `t3.large`: **8 GiB (8,192 MiB)**
- **Elasticsearch:** 3,072 MiB container limit (1,536 MiB JVM heap, 1,536 MiB off-heap/Lucene)
- **Apache Kafka:** 1,536 MiB container limit (1,024 MiB JVM heap, 512 MiB off-heap/OS page cache)
- **PostgreSQL:** 1,024 MiB container limit (shared buffers, work mem, connection overhead)
- **Host OS & System Overhead:** ~2,560 MiB remaining for Linux kernel, Docker engine, SSM Agent,
  and filesystem page cache.

## Backup, Recovery and Operations Runbook

1. **EBS Persistence & Instance Replacement:**
   If the EC2 instance terminates or requires replacement (e.g. for AMI updates):
   - The EBS volume `/dev/xvdf` remains intact with all databases and data.
   - A newly launched instance attaches to the existing EBS volume.
   - User-data detects the existing XFS filesystem via `blkid` and mounts it without formatting.
   - Docker Compose starts with data directories preserved.

2. **PostgreSQL Logical Backups:**
   Backup:
   ```bash
   docker exec huellamap-<env>-postgres pg_dump -U huellamap_admin keycloak > keycloak_backup.sql
   docker exec huellamap-<env>-postgres pg_dump -U huellamap_admin reports > reports_backup.sql
   ```
   Restore:
   ```bash
   docker exec -i huellamap-<env>-postgres psql -U huellamap_admin -d keycloak < keycloak_backup.sql
   docker exec -i huellamap-<env>-postgres psql -U huellamap_admin -d reports < reports_backup.sql
   ```

3. **EBS Snapshot Strategy:**
   Snapshots can be taken manually via AWS CLI prior to significant schema migrations:
   ```bash
   aws ec2 create-snapshot --volume-id <vol-id> --description "Pre-migration backup"
   ```

4. **Single-Node Availability Disclaimer:**
   This infrastructure is designed for academic evaluation. Single-node PostgreSQL, Kafka, and
   Elasticsearch do not provide High Availability (HA) or multi-AZ automated failover.

## Cost Estimates

| Component | Specification | Monthly Cost (us-east-1) |
|---|---|---|
| EC2 Host | `t3.large` On-Demand (730 hrs @ $0.0832/hr) | ~$60.74 |
| Persistent Storage | 50 GiB gp3 EBS (@ $0.08/GB-mo) | ~$4.00 |
| Root Volume | 20 GiB gp3 EBS (@ $0.08/GB-mo) | ~$1.60 |
| Public IPv4 | In-use public IPv4 (730 hrs @ $0.005/hr) | ~$3.65 |
| **Total per Environment** | | **~$69.99 / month** |

Both QA and PROD combined: ~$140 / month for data infrastructure.

This figure is scoped only to the HM-21 data tier and does not include the rest of
the platform. Existing infrastructure adds roughly US$24 per environment for the
Application Load Balancer and associated public IPv4 addresses, approximately
US$15.33 per environment for the current `t3.small` application instance, the
application root gp3 volume and public IPv4 address, plus under US$1 per environment
for ECR storage. Combined platform estimates should therefore use roughly US$80/month
for existing compute/load-balancer/ECR infrastructure and add approximately
US$140/month for both HM-21 data hosts.

## Safe Shutdown and Recovery

- Stop data services first with `docker compose --project-name huellamap-<environment>-data --project-directory /opt/huellamap --file /opt/huellamap/compose.yaml down`, then stop the EC2 instance only
  through the AWS EC2 stop operation. EC2 stop/start preserves the attached EBS volume.
- Do not use EC2 terminate or `terraform destroy` for routine cost savings.
- Keep `prevent_destroy = true`; it is intentional data protection. Routine shutdown
  is EC2 stop/start, not removal of the EBS resource lifecycle.

## Docker Compose migration (prepared, not executed)

The deployed QA and PROD instances are not changed by Terraform user-data updates. Use the
SSM migration helper only after explicit approval:

```powershell
.\scripts\migrate-data-compose.ps1 -Environment qa -AwsProfile huellamap-qa -InstanceId i-097893165309ce99f
.\scripts\migrate-data-compose.ps1 -Environment prod -AwsProfile huellamap-prod -InstanceId i-015c8d0391debda26
```

The helper verifies the AWS account, instance tag, and SSM online state before sending the
version-controlled migration script. On the host, the script verifies the expected AWS account,
mounted EBS volume, current healthy containers, and Compose project identity. It makes a
content-addressed backup of the current Compose file and systemd unit, validates the candidate
configuration, atomically installs `compose.yaml` and the modern systemd unit, then reloads only
systemd metadata. It does not run `up`, `down`, or restart containers. A repeated migration is a
no-op; the reported backup ID is accepted by the helper's rollback mode:

```powershell
.\scripts\migrate-data-compose.ps1 -Environment qa -AwsProfile huellamap-qa -InstanceId <qa-instance-id> -Rollback -BackupId <backup-id>
```

Rollback restores the backed-up configuration and systemd unit without restarting containers.
The migration keeps the old configuration in `/var/backups/huellamap-compose/` and removes the
old deployed filename only after validation. The Compose project name, container IDs, networks,
and persistent mounts are checked before and after the migration. Since running containers are
not restarted, expected service downtime is zero; operators should still schedule a maintenance
window in case a rollback or subsequent restart is needed.
