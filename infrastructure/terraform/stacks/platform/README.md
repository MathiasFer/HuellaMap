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
| `main.tf` | `networking` and `security` module calls |
| `guards.tf` | Caller identity precondition |
| `outputs.tf` | Stable outputs consumed by future stacks |

## Modules

- `../../modules/networking`: VPC, two availability zones, two public subnets,
  two private subnets, internet gateway, public and private route tables and an
  optional S3 gateway endpoint.
- `../../modules/security`: load balancer, application and data security
  groups.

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
| `app_security_group_id`, `launch_template_security_group_ids` | Launch template and target group |
| `data_security_group_id` | RDS, ElastiCache, OpenSearch or Kafka clusters |
| `target_group_vpc_id` | Target group creation |
| `security_group_ids` | Any consumer that needs the role map |
| `internet_gateway_id`, `public_route_table_id`, `private_route_table_id` | Network troubleshooting and future route changes |
| `aws_account_id`, `aws_region`, `environment` | Deployment verification |

### Egress note for future compute

Private subnets have no default route, so instances placed there cannot reach
the internet. Before placing an Auto Scaling Group in the private subnets,
decide between NAT gateways, VPC endpoints or public placement. The decision is
tracked in ADR 0001.
