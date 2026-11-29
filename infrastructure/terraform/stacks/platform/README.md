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
| `main.tf` | `networking`, `security`, `ecr` and `load_balancer` module calls |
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
