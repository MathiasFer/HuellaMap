variable "environment" {
  description = "Deployment environment. Must match the environment directory used to run Terraform."
  type        = string

  validation {
    condition     = contains(["qa", "prod"], var.environment)
    error_message = "environment must be one of: qa, prod."
  }
}

variable "aws_region" {
  description = "AWS region used by the provider. Must match the region declared in the environment backend configuration."
  type        = string
  default     = "us-east-1"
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

variable "expected_account_id" {
  description = "AWS account ID that must match the caller identity before any plan or apply is accepted"
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}$", var.expected_account_id))
    error_message = "expected_account_id must be a 12 digit AWS account ID. Fill it from the account that runs the HM-15 bootstrap."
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

variable "public_subnet_cidrs" {
  description = "IPv4 CIDR blocks for the public subnets, one per availability zone"
  type        = list(string)

  validation {
    condition     = alltrue([for cidr in var.public_subnet_cidrs : can(cidrhost(cidr, 0))])
    error_message = "Every public_subnet_cidrs entry must be a valid IPv4 CIDR block."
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

variable "az_count" {
  description = "Number of availability zones spanned by the public and private subnets"
  type        = number
  default     = 2

  validation {
    condition     = var.az_count >= 2 && var.az_count <= 4
    error_message = "az_count must be between 2 and 4."
  }
}

variable "availability_zones" {
  description = "Explicit availability zone names. When empty the first az_count available zones in the region are selected."
  type        = list(string)
  default     = []
}

variable "enable_s3_gateway_endpoint" {
  description = "Creates a free S3 gateway endpoint so private subnets can reach S3 without NAT"
  type        = bool
  default     = false
}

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

variable "app_ports" {
  description = "TCP ports of the application tier, reachable only from the load balancer security group"
  type        = list(number)
  default     = [8080]
}

variable "data_ports" {
  description = "TCP ports of the data tier, reachable only from the application security group"
  type        = list(number)
  default     = [5432, 9200, 9092]
}

variable "app_egress_cidr_blocks" {
  description = "IPv4 CIDR blocks the application tier may reach over HTTPS"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "extra_tags" {
  description = "Environment specific tags merged into every resource. Name and Tier tags are managed by the modules."
  type        = map(string)
  default     = {}
}
