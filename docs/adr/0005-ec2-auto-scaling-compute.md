# ADR 0005: EC2 Auto Scaling Compute

- Status: Accepted
- Date: 2026-11-29
- Ticket: HM-20
- Related: HM-16 (networking and security groups), HM-17 (application load
  balancer), HM-18 (independent QA and production environments), HM-19
  (Amazon ECR), ADR 0001 (single codebase), ADR 0002 (public application
  load balancer), ADR 0004 (Amazon ECR container registry)

## Context

QA (account `485209667102`) and production (account `911352156609`) each run
a VPC with two public and two private subnets, an internet facing Application
Load Balancer with a fixed HTTP 200 response, an application target group on
port 8080, and three private ECR repositories. The private subnets have no
NAT gateway, so anything that must reach the internet (package repositories,
Docker, ECR) needs a public IPv4 address or a paid egress path. AWS Academy
provides `LabInstanceProfile`/`LabRole` (with
`AmazonEC2ContainerRegistryReadOnly` already attached) and forbids creating
new IAM roles without approval. HM-20 adds the first application hosts for
the three Sprint 1 microservices without running the services yet.

## Decision

1. **One reusable compute module.**
   `modules/compute` contains one launch template, one Auto Scaling Group and
   one CPU target tracking policy. It is called once from `stacks/platform`,
   so QA and production run identical code and differ only through their
   variable files, exactly like every previous module.

2. **Instance size: `t3.small` (2 vCPU, 2 GiB), configurable.**
   It is the smallest burstable instance that can host a Docker daemon plus
   the temporary Nginx endpoint with headroom, and it is available in every
   Availability Zone of `us-east-1` in both accounts (verified with
   `describe-instance-type-offerings`). Instances are On-Demand with
   `cpu_credits = "standard"`, so a CPU spike beyond the baseline throttles
   instead of generating surplus credit charges. The instance type, capacity
   and root volume size are variables (`compute_instance_type`,
   `compute_min_size`, `compute_desired_capacity`, `compute_max_size`,
   `compute_root_volume_size`).

3. **Amazon Linux 2023, x86_64, resolved from the official SSM parameter.**
   The launch template reads
   `/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64`
   (verified readable in both accounts), which always points at the current
   official Amazon Linux 2023 x86_64 AMI. An explicit `compute_ami_id`
   override pins a specific AMI when reproducibility across time matters
   more than freshness. A new AMI creates a new launch template version;
   running instances are never replaced by that update alone, they only pick
   up the new AMI at the next natural instance replacement or refresh.

4. **Public subnet placement with public IPv4.**
   Instances run in the two existing public subnets with
   `associate_public_ip_address = true` because the alternative (private
   subnets) would require NAT gateways or paid VPC endpoints for outbound
   HTTPS. Inbound stays locked down: the existing application security
   group only admits port 8080 from the load balancer security group; no
   SSH, no application port to the internet. Outbound needs only HTTPS (443)
   for `dnf`, Docker and ECR, which the application security group already
   allows. DNS (Route 53 Resolver), Amazon Time Sync and the instance
   metadata service are exempt from security group evaluation by AWS design,
   so no security group rule had to be added or changed. The tradeoff is
   accepted for the academic budget and is revisited when the application
   tier grows (ADR 0001 keeps the decision under review).

5. **IAM: reuse `LabInstanceProfile`.**
   The launch template attaches the existing `LabInstanceProfile`
   (verified in both accounts, role `LabRole`). No IAM role, policy or
   instance profile is created. `LabRole` already carries
   `AmazonEC2ContainerRegistryReadOnly`, which includes
   `ecr:GetAuthorizationToken`, so the instances can authenticate to ECR.
   The VocLab policies attached to `LabRole` remain unreadable
   (`iam:GetPolicy` is explicitly denied), so their statements stay
   unverified; user data proves the effective permissions at boot by
   performing a real ECR authentication.

6. **Idempotent cloud-init user data.**
   `templates/user-data.sh.tftpl` runs with `set -euo pipefail`, logs to
   `/var/log/huellamap-userdata.log` (and to the cloud-init log), and then:
   installs and starts Docker with a `json-file` log rotation
   (`max-size 10m`, `max-file 3`), installs Nginx, listens on port 8080,
   serves `/health` as HTTP 200 and `/` as an environment specific page that
   identifies the instance, enables both systemd services, verifies both
   endpoints locally, and finally verifies ECR authentication with the
   instance role while discarding the authorization token so it is never
   logged. Application images are not pulled because the repositories are
   still empty; Keycloak, Spring Boot, PostgreSQL, Kafka, Elasticsearch and
   the scraper are out of scope for HM-20. The local HTTP checks run before
   the script exits, so a healthy target group response means the instance
   finished initialization.

7. **Staged load balancer activation (Stage A and Stage B).**
   Stage A creates the compute stack while `lb_default_action` stays
   `"fixed-response"`, so the public endpoint keeps answering HTTP 200 with
   `HuellaMap <env> - OK`. The Auto Scaling Group registers its instances
   with the target group, but because no listener uses that target group
   yet, the targets report `unused` (`Target.NotInUse`) and the traffic
   source stays in `Adding`. AWS does not terminate instances in that state
   ("If no registered instances pass the health checks ... Amazon EC2 Auto
   Scaling doesn't terminate and replace the instances"), and
   `wait_for_capacity_timeout = "0s"` keeps the apply from blocking on a
   capacity state that cannot occur yet. Stage B, run only after the
   instance verification checklist passes, sets
   `lb_default_action = "forward"` in the environment variable file; the
   listener default action updates in place, health checks start, and the
   target group turns `InService`. Rolling back is the same switch back to
   `"fixed-response"`: an in-place listener update that never replaces or
   destroys the load balancer.

8. **Auto Scaling behavior.**
   Minimum 1, desired 1, maximum 2 (per environment variables), ELB health
   checks with a 300 second grace period, 300 second instance warmup, and a
   target tracking policy on `ASGAverageCPUUtilization` at 65 percent.
   `desired_capacity` is created from configuration and then ignored
   (`lifecycle.ignore_changes`), so the scaling policy and deliberate
   scaling operations own it and Terraform never fights them; drift in
   `desired_capacity` is therefore expected and harmless, while `min_size`
   and `max_size` stay Terraform-managed. Launch template changes create a
   new template version (`update_default_version = true`) and never replace
   running instances; controlled replacement is an explicit
   `aws autoscaling start-instance-refresh` (rolling, 50 percent minimum
   healthy, auto rollback configured in the module). Scaling the QA
   environment to zero for cost control is a two-step, plan reviewed
   operation documented in the stack README: set `compute_min_size = 0`,
   apply, then set desired capacity to zero with the AWS CLI (the ignored
   attribute stays where the scaler or the CLI left it). One instance is not
   high availability, and this ADR does not claim it is.

9. **The Auto Scaling Group scales the host, not the services.**
   HM-20 provisions application hosts as a whole. Scaling out gives a second
   host that runs the same Nginx placeholder; it does not scale
   identity-service, reports-service or search-service independently. Per
   service scaling, if ever needed, requires separate target groups,
   separate containers and a decision recorded in a later ADR.

## Consequences

- **Cost.** One `t3.small` On-Demand instance per environment is about
  US$15.33 per month (730 hours at the us-east-1 list price of
  US$0.021/hour), so about US$31 per month for both environments. Combined
  with the two load balancers (about US$48, ADR 0002/0003) and the ECR
  registries (under about US$1, ADR 0004) the platform costs roughly
  US$80 per month while both environments run at full capacity. Standard
  CPU credits avoid surplus credit charges; scaling QA to zero removes the
  QA instance cost until it is needed again.
- **2 GiB memory is the binding constraint.** A Keycloak container plus two
  Spring Boot services plus the Docker daemon and Nginx will not fit
  comfortably on one `t3.small`. Memory and CPU sizing tests must run before
  the three services are deployed together on the same host; until then the
  services are deployed one at a time with measurements, or the instance
  type is raised through `compute_instance_type`.
- **Future container deployment** reuses the same hosts: a later ticket
  updates the user data (or adds a systemd unit) to pull the images whose
  digests were promoted per ADR 0004, then performs a controlled instance
  refresh. No new instance family, no new security group and no new IAM
  object is required.
- **Safe shutdown.** Stage B back to `"fixed-response"` restores the fixed
  HTTP 200 without touching the load balancer; `compute_min_size = 0` plus
  a desired capacity of zero stops the compute cost; destroying compute with
  `deploy.ps1 -Action destroy` still requires `-ConfirmDestroy` (and
  `-AllowProdDestroy` in production) and is blocked while the load balancer
  protection and account guards are in place.
- The scraper, databases and application microservices remain out of scope,
  and no NAT gateway, paid VPC endpoint, new ALB or new IAM resource is
  created.
