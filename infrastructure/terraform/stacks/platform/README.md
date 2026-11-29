# Platform Stack

Single Terraform root module deployed to QA and Production. The environment is
selected only by the variable file and backend configuration passed by
`deploy.ps1`.

## Structure

| File | Purpose |
| --- | --- |
| `backend.tf` | Partial S3 backend, completed from `environments/<env>/backend.hcl` |
| `versions.tf` | Terraform and AWS provider version constraints |
| `providers.tf` | AWS provider with environment aware default tags |
| `variables.tf` | All tunable inputs with validation rules |
| `main.tf` | `networking`, `security`, `ecr`, `compute` and `load_balancer` module calls |
| `guards.tf` | Caller identity precondition |
| `outputs.tf` | Stable outputs consumed by future stacks |

## Modules

- `../../modules/networking`: VPC, two availability zones, two public subnets,
  two private subnets, internet gateway, public and private route tables and an
  optional S3 gateway endpoint.
- `../../modules/security`: load balancer, application and data security
  groups.
- `../../modules/load-balancer`: internet facing Application Load Balancer,
  target groups, HTTP and HTTPS listeners and listener rules.
- `../../modules/ecr`: private container repositories with immutable tags,
  scan on push, AES256 encryption and an untagged image lifecycle policy.
- `../../modules/compute`: Amazon Linux 2023 launch template, Auto Scaling
  Group, target group registration and CPU target tracking policy.
- `../../modules/data`: Dedicated data EC2 instance, decoupled persistent gp3 EBS
  volume, Docker Compose stack with PostgreSQL 16 (PostGIS), Apache Kafka 3.9
  (KRaft single-node), Elasticsearch 8.17, systemd supervision and SSM secret retrieval.

## Account guard

`guards.tf` declares a `terraform_data` resource with a precondition that
compares `data.aws_caller_identity.current.account_id` against
`var.expected_account_id`. A mismatch aborts the plan before any resource is
evaluated.

## Outputs

| Output | Intended consumer |
| --- | --- |
| `vpc_id`, `vpc_cidr_block`, `availability_zones` | Any network aware resource |
| `public_subnet_ids` / `alb_subnet_ids` | Internet facing Application Load Balancer |
| `private_subnet_ids` / `autoscaling_subnet_ids` | Auto Scaling Group placement |
| `public_subnet_ids_by_az`, `private_subnet_ids_by_az` | Availability zone aware target groups |
| `alb_security_group_id` | Load balancer security group |
| `alb_dns_name`, `alb_zone_id` | Public endpoint and Route 53 alias record |
| `alb_arn`, `alb_name`, `alb_arn_suffix` | Load balancer identification and CloudWatch dimensions |
| `alb_http_listener_arn`, `alb_https_listener_arn` | Future listener rules and certificates |
| `alb_target_group_arn`, `alb_target_group_arns`, `alb_target_group_names` | Target registration for the future compute |
| `alb_target_group_arn_suffix` | CloudWatch metrics of the default target group |
| `app_security_group_id`, `launch_template_security_group_ids` | Launch template and target group |
| `data_security_group_id` | RDS, ElastiCache, OpenSearch or Kafka clusters |
| `target_group_vpc_id` | Target group creation |
| `security_group_ids` | Any consumer that needs the role map |
| `internet_gateway_id`, `public_route_table_id`, `private_route_table_id` | Network troubleshooting and future route changes |
| `aws_account_id`, `aws_region`, `environment` | Deployment verification |
| `ecr_repository_names`, `ecr_repository_urls`, `ecr_repository_arns` | Docker push, Docker pull and IAM policy resources |
| `ecr_registry_id`, `ecr_registry_url` | Registry host for login and CI configuration |
| `compute_launch_template_id`, `compute_launch_template_latest_version`, `compute_launch_template_name` | Launch template verification and controlled instance refresh |
| `compute_autoscaling_group_name`, `compute_autoscaling_group_arn` | Auto Scaling Group verification and scaling operations |
| `compute_scaling_policy_arn` | Target tracking policy inspection |
| `compute_ami_id`, `compute_instance_profile_arn` | AMI and IAM verification |
| `data_instance_id`, `data_instance_arn` | SSM Run Command and EC2 instance management |
| `data_private_ip`, `data_public_ip` | Private application endpoint and outbound connectivity |
| `data_volume_id` | Persistent EBS volume inspection and backup |
| `data_postgres_host`, `data_postgres_port`, `data_postgres_endpoint` | PostgreSQL database connectivity for Identity and Reports services |
| `data_kafka_bootstrap_servers`, `data_kafka_port` | Kafka bootstrap address for event producers/consumers |
| `data_elasticsearch_endpoint`, `data_elasticsearch_port` | Elasticsearch HTTP endpoint for Search Service |
| `data_secret_parameter_prefix` | SSM Parameter Store credential path |

## Container registry

HM-19 adds the `ecr` module with three private repositories per account:
`huellamap/identity-service`, `huellamap/reports-service` and
`huellamap/search-service`. Tags are immutable, images are scanned on push,
encryption is AES256, `force_delete` stays false and untagged images expire
after 14 days while tagged release images are kept for deployments and
rollbacks. Inputs: `ecr_repositories`, `ecr_untagged_expiration_days` and
`ecr_enable_registry_scanning`. The module adds seven resources per
environment (three repositories, three lifecycle policies and one registry
scanning configuration). Image tagging, QA to production promotion by
digest, IAM policy templates and the cost reference are documented in the
Terraform README and ADR 0004.

## Compute

HM-20 adds the `compute` module: one Amazon Linux 2023 launch template, one
Auto Scaling Group in the two public subnets with a public IPv4 address, one
target group registration and one CPU target tracking policy at 65 percent.
Instances are `t3.small` On-Demand with standard CPU credits, an encrypted
20 GiB gp3 root volume, IMDSv2 required, and the existing
`LabInstanceProfile`. Inbound is unchanged: only port 8080 from the load
balancer security group. Inputs: `compute_instance_type`, `compute_ami_id`,
`compute_min_size`, `compute_desired_capacity`, `compute_max_size`,
`compute_target_cpu_utilization`, `compute_health_check_grace_period`,
`compute_instance_warmup`, `compute_root_volume_size` and
`compute_associate_public_ip_address`. Design decisions and the cost
reference are documented in ADR 0005.

### Staged deployment runbook

**Stage A (compute only, the endpoint keeps answering the fixed HTTP 200).**

```powershell
cd infrastructure/terraform

# 1. Plan and apply QA first
./deploy.ps1 -Environment qa -Action plan  -AwsProfile huellamap-qa   # Plan: 3 to add, 0 to change, 0 to destroy
./deploy.ps1 -Environment qa -Action apply -AwsProfile huellamap-qa   # requires explicit authorization

# 2. Launch template verification
$lt = (./deploy.ps1 -Environment qa -Action output -Json -AwsProfile huellamap-qa | ConvertFrom-Json)
$lt.compute_launch_template_id.value
aws ec2 describe-launch-template-templates --profile huellamap-qa `
  --launch-template-ids $lt.compute_launch_template_id.value `
  --query 'LaunchTemplates[0].{Latest:LatestVersionNumber,AMI:LaunchTemplateData.ImageId,Type:LaunchTemplateData.InstanceType,IMDS:LaunchTemplateData.MetadataOptions.HttpTokens}'

# 3. Auto Scaling Group verification
aws autoscaling describe-auto-scaling-groups --profile huellamap-qa `
  --auto-scaling-group-names $lt.compute_autoscaling_group_name.value `
  --query 'AutoScalingGroups[0].{Min:MinSize,Desired:DesiredCapacity,Max:MaxSize,Health:HealthCheckType,Grace:HealthCheckGracePeriod,Instances:Instances[].{id:InstanceId,state:LifecycleState}}'

# 4. EC2 instance verification
aws ec2 describe-instances --profile huellamap-qa `
  --filters "Name=tag:Name,Values=huellamap-qa-app" "Name=instance-state-name,Values=running" `
  --query 'Reservations[].Instances[].{id:InstanceId,az:Placement.AvailabilityZone,ip:PublicIpAddress,type:InstanceType}'

# 5. Cloud-init diagnostics (SSM session or EC2 serial/system log)
aws ssm start-session --profile huellamap-qa --target <instance-id>   # then:
#   cloud-init status --long
#   tail -n 50 /var/log/huellamap-userdata.log
#   sudo tail -n 50 /var/log/cloud-init-output.log

# 6. ECR authentication verification (the same check the user data performs)
aws ssm start-session --profile huellamap-qa --target <instance-id>   # then:
#   aws ecr get-login-password --region us-east-1 >/dev/null && echo ECR_OK
#   the token itself must never be printed or logged

# 7. Target group health: expect "unused" (Target.NotInUse) while no
#    listener uses the target group. This is expected in Stage A.
aws elbv2 describe-target-health --profile huellamap-qa `
  --target-group-arn <app-target-group-arn>

# 8. HTTP endpoint verification: still the fixed response
$albDns = $lt.alb_dns_name.value
(Invoke-WebRequest -UseBasicParsing "http://$albDns").Content   # HuellaMap qa - OK
```

**Stage B (activate forwarding, only after steps 2 to 8 pass).**

```powershell
# 1. In environments/qa/env.tfvars set: lb_default_action = "forward"
./deploy.ps1 -Environment qa -Action plan  -AwsProfile huellamap-qa   # 1 to update (listener default action, in place)
./deploy.ps1 -Environment qa -Action apply -AwsProfile huellamap-qa   # requires explicit authorization

# 2. The target group must now report healthy and the traffic source InService
aws elbv2 describe-target-health --profile huellamap-qa --target-group-arn <app-target-group-arn>
aws autoscaling describe-traffic-sources --profile huellamap-qa --auto-scaling-group-name <asg-name>

# 3. The HTTP endpoint now returns the compute instance page
(Invoke-WebRequest -UseBasicParsing "http://$albDns").Content   # HuellaMap qa compute instance
```

Repeat Stage A and then Stage B for production
(`-AwsProfile huellamap-prod`) only after QA passes both stages. The
production listener keeps its deletion protection throughout.

**Rollback.** Set `lb_default_action = "fixed-response"` again and apply:
the listener default action updates in place, the load balancer is never
replaced, and the endpoint answers the fixed HTTP 200 immediately.

**Scale QA to zero (cost control).** Set `compute_min_size = 0` in
`environments/qa/env.tfvars` and apply, then run
`aws autoscaling update-auto-scaling-group --profile huellamap-qa
--auto-scaling-group-name <asg-name> --desired-capacity 0`.
`desired_capacity` is ignored by Terraform on purpose, so the value set by
the scaling policy or by the CLI persists, while `min_size` and `max_size`
remain Terraform-managed. To restore, set `compute_min_size = 1` and apply:
the Auto Scaling Group raises desired capacity back to the minimum.

**Desired capacity drift and instance replacement.** A plan that shows only
`desired_capacity` changing means the target tracking policy or an operator
scaled the group; applying is harmless because the attribute is ignored.
Launch template edits (for example a new AMI) create a new template version
and do not replace running instances. To replace them on purpose:

```powershell
aws autoscaling start-instance-refresh --profile huellamap-qa `
  --auto-scaling-group-name <asg-name> `
  --preferences MinHealthyPercentage=50,InstanceWarmup=300
```

The refresh is rolling and configured with auto rollback in the module.

## Load balancer

HM-17 adds one internet facing Application Load Balancer in the two public
subnets, using the HM-16 load balancer security group. The HTTP listener on
port 80 returns a fixed HTTP 200 response while no application target exists,
so the first apply is verifiable without compute resources. Design decisions
and the cost reference are documented in ADR 0002.

Inputs: `lb_target_groups`, `lb_default_target_group_key`,
`lb_default_action`, `lb_listener_rules`, `lb_https_enabled`,
`lb_certificate_arn`, `lb_enable_deletion_protection` and `lb_idle_timeout`.

Verification after a successful `apply`:

```powershell
# 1. Read the public DNS name from the outputs
$albDns = (./deploy.ps1 -Environment qa -Action output -Json | ConvertFrom-Json).alb_dns_name.value

# 2. The HTTP listener must answer 200 with the fixed body
$response = Invoke-WebRequest -UseBasicParsing "http://$albDns"
$response.StatusCode   # 200
$response.Content      # HuellaMap qa - OK
```

Expected result: HTTP status `200` and body `HuellaMap qa - OK`. The target
groups appear with no registered target, which is expected until the Auto
Scaling Group ticket lands.

The load balancer is billed hourly. Tear it down when the environment no
longer needs it, or accept the cost documented in ADR 0002.

### Egress note for future compute

Private subnets have no default route, so instances placed there cannot reach
the internet. Before placing an Auto Scaling Group in the private subnets,
decide between NAT gateways, VPC endpoints or public placement. The decision is
tracked in ADR 0001.

## Persistent data infrastructure (HM-21)

HM-21 provisions a dedicated, stateful data EC2 instance hosting PostgreSQL 16
(with PostGIS), Apache Kafka 3.9 (KRaft single-node), and Elasticsearch 8.17.
Persistent storage is decoupled using a separate 50 GiB gp3 encrypted EBS volume
protected with `prevent_destroy = true`.

### 1. Secret provisioning (Prerequisite)

Before applying the data infrastructure, store the service passwords in AWS Systems
Manager Parameter Store as SecureString parameters. No passwords are stored in git or
Terraform:

```powershell
# Auto-generate cryptographically secure passwords for QA
.\scripts\provision-data-secrets.ps1 -Environment qa -AwsProfile huellamap-qa -AutoGenerate
```

Parameters created:
- `/huellamap/<env>/data/postgres/admin-password`
- `/huellamap/<env>/data/postgres/keycloak-password`
- `/huellamap/<env>/data/postgres/reports-password`
- `/huellamap/<env>/data/elasticsearch/password`
- `/huellamap/<env>/data/elasticsearch/search-password`

### 2. Staged deployment

```powershell
# 1. Preview changes; existing QA/PROD plans currently show 0 add, 1 in-place
#    data-instance user-data update, and 0 destroy.
.\deploy.ps1 -Environment qa -Action plan -AwsProfile huellamap-qa

# 2. Apply infrastructure under explicit user authorization
.\deploy.ps1 -Environment qa -Action apply -AwsProfile huellamap-qa
```

### 3. Remote service verification

Audit EBS mount, Docker health, database roles, Kafka broker, and Elasticsearch
via AWS Systems Manager Run Command (no SSH required):

```powershell
.\scripts\verify-data-services.ps1 -Environment qa -AwsProfile huellamap-qa
```

### 4. Recovery and maintenance runbook

- **Safe instance replacement:** The persistent EBS volume retains all data.
  If the EC2 instance is terminated or replaced, the new instance attaches the
  volume, detects the existing filesystem with `blkid`, and mounts it without formatting.
- **Service refresh:** To reload SSM-backed environment values and converge the
  running Compose project without instance replacement:
  ```powershell
  # Refresh the QA Compose stack; use the PROD project name and profile for PROD.
  aws ssm send-command --profile huellamap-qa --instance-ids <data-instance-id> `
    --document-name "AWS-RunShellScript" `
    --parameters 'commands=["/opt/huellamap/fetch-secrets.sh", "docker compose --project-name huellamap-qa-data --project-directory /opt/huellamap --file /opt/huellamap/compose.yaml up --detach --remove-orphans --wait --wait-timeout 600"]'
  ```
- **PostgreSQL logical backup:**
  ```bash
  docker exec huellamap-qa-postgres pg_dump -U huellamap_admin reports > reports.sql
  ```
