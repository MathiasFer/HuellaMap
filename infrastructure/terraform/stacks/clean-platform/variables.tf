variable "alb_ingress_cidr_blocks" {
  description = "IPv4 CIDR blocks allowed to reach the load balancer listeners"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "alb_listener_ports" {
  description = "TCP ports exposed by the load balancer listeners"
  type        = list(number)
  default     = [80, 443]
}

variable "app_egress_cidr_blocks" {
  description = "IPv4 CIDR blocks the application tier may reach over HTTPS"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "app_ports" {
  description = "TCP ports of the application tier, reachable only from the load balancer security group"
  type        = list(number)
  default     = [8080]
}

variable "availability_zones" {
  description = "Explicit availability zone names. When empty the first az_count available zones in the region are selected."
  type        = list(string)
  default     = []
}

variable "aws_region" {
  description = "AWS region used by the provider. Must match the region declared in the environment backend configuration."
  type        = string
  default     = "us-east-1"
}

variable "az_count" {
  description = "Number of availability zones spanned by the public and private subnets"
  type        = number
  default     = 2

  validation {
    condition     = var.az_count >= 2 && var.az_count <= 4
    error_message = "az_count must be between 2 and 4."
  }
}

variable "data_egress_cidr_blocks" {
  description = "IPv4 CIDR blocks the data tier may reach over HTTPS for package repositories, container images and AWS APIs"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "data_kafka_port" {
  description = "TLS port of the Apache Kafka broker. There is no plain port."
  type        = number
  default     = 9094
}

variable "data_ports" {
  description = "TCP ports of the data tier, reachable only from the application security group"
  type        = list(number)
  default     = [9200, 9094]
}

variable "data_postgres_port" {
  description = "TCP port of the PostgreSQL service"
  type        = number
  default     = 5432
}

variable "ecr_enable_registry_scanning" {
  description = "Applies the account wide BASIC scan-on-push rule. Disable it when custom registry scanning rules must be preserved or when IAM denies ecr:PutRegistryScanningConfiguration."
  type        = bool
  default     = true
}

variable "ecr_repositories" {
  description = "Container repositories consumed by the ECR module, keyed by service name. The repository name is <project_name>/<key>. The supported attributes are documented in modules/ecr/variables.tf."
  type        = any

  default = {
    identity-service  = {}
    reports-service   = {}
    search-service    = {}
    analytics-service = {}
    storage-renewer   = {}
    web               = {}
  }
}

variable "ecr_untagged_expiration_days" {
  description = "Days after push before untagged images expire. Tagged release images are never expired automatically."
  type        = number
  default     = 14

  validation {
    condition     = var.ecr_untagged_expiration_days >= 1 && var.ecr_untagged_expiration_days <= 3650
    error_message = "ecr_untagged_expiration_days must be between 1 and 3650."
  }
}

variable "enable_s3_gateway_endpoint" {
  description = "Creates a free S3 gateway endpoint so private subnets can reach S3 without NAT"
  type        = bool
  default     = false
}

variable "environment" {
  description = "Deployment environment. Must match the environment directory used to run Terraform."
  type        = string

  validation {
    condition     = contains(["qa", "prod"], var.environment)
    error_message = "environment must be one of: qa, prod."
  }
}

variable "expected_account_id" {
  description = "AWS account ID that must match the caller identity before any plan or apply is accepted"
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}$", var.expected_account_id))
    error_message = "expected_account_id must be a 12 digit AWS account ID. Fill it from the account that runs the HM-15 bootstrap."
  }
}

variable "extra_tags" {
  description = "Environment specific tags merged into every resource. Name and Tier tags are managed by the modules."
  type        = map(string)
  default     = {}
}

variable "frontend_deploy_principal_arn" {
  description = "ARN of the IAM principal that publishes frontend artifacts from CI (the AWS Academy CI user, e.g. arn:aws:iam::<account>:user/<ci-user>). Null disables the deploy grant; set it before the first frontend publish."
  type        = string
  default     = null

  validation {
    condition     = var.frontend_deploy_principal_arn == null || can(regex("^arn:aws[a-z-]*:iam::[0-9]{12}:(user|role)/.+$", var.frontend_deploy_principal_arn))
    error_message = "frontend_deploy_principal_arn must be null or a full IAM user/role ARN."
  }
}

variable "frontend_read_principal_arns" {
  description = "ARNs of IAM principals granted read-only access to the frontend bucket. The application instances sync the active frontend release through their instance role (AWS Academy LabRole)."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for arn in var.frontend_read_principal_arns : can(regex("^arn:aws[a-z-]*:iam::[0-9]{12}:(user|role)/.+$", arn))])
    error_message = "Every frontend_read_principal_arns entry must be a full IAM user/role ARN."
  }
}

variable "lb_certificate_arn" {
  description = "ACM certificate ARN used by the HTTPS listener. Empty until the domain is available."
  type        = string
  default     = null
}

variable "lb_default_target_group_key" {
  description = "Key of the target group used once the load balancer default action becomes forward"
  type        = string
  default     = "app"
}

variable "lb_enable_deletion_protection" {
  description = "Prevents accidental deletion of the load balancer. Recommended for production only."
  type        = bool
  default     = false
}

variable "lb_https_enabled" {
  description = "Creates the HTTPS listener. Requires lb_certificate_arn once the domain is available."
  type        = bool
  default     = false
}

variable "lb_idle_timeout" {
  description = "Idle connection timeout of the load balancer in seconds"
  type        = number
  default     = 60

  validation {
    condition     = var.lb_idle_timeout >= 1 && var.lb_idle_timeout <= 4000
    error_message = "lb_idle_timeout must be between 1 and 4000 seconds."
  }
}

variable "private_subnet_cidrs" {
  description = "IPv4 CIDR blocks for the private subnets, one per availability zone"
  type        = list(string)

  validation {
    condition     = alltrue([for cidr in var.private_subnet_cidrs : can(cidrhost(cidr, 0))])
    error_message = "Every private_subnet_cidrs entry must be a valid IPv4 CIDR block."
  }
}

variable "project_name" {
  description = "Project name used as a prefix for resource naming and tagging"
  type        = string
  default     = "huellamap"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,30}$", var.project_name))
    error_message = "project_name must be lowercase alphanumeric characters with optional hyphens (2 to 31 characters)."
  }
}

variable "public_subnet_cidrs" {
  description = "IPv4 CIDR blocks for the public subnets, one per availability zone"
  type        = list(string)

  validation {
    condition     = alltrue([for cidr in var.public_subnet_cidrs : can(cidrhost(cidr, 0))])
    error_message = "Every public_subnet_cidrs entry must be a valid IPv4 CIDR block."
  }
}

variable "vpc_cidr" {
  description = "IPv4 CIDR block assigned to the VPC"
  type        = string

  validation {
    condition     = can(cidrhost(var.vpc_cidr, 0))
    error_message = "vpc_cidr must be a valid IPv4 CIDR block."
  }
}
