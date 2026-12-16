variable "project_name" {
  description = "Project name used as a prefix for resource naming"
  type        = string
  default     = "huellamap"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,30}$", var.project_name))
    error_message = "project_name must be lowercase alphanumeric characters with optional hyphens (2 to 31 characters)."
  }
}

variable "environment" {
  description = "Deployment environment identifier used for naming and tagging"
  type        = string
}

variable "region" {
  description = "AWS region where the VPC is deployed. Used to resolve regional AWS service names."
  type        = string
}

variable "vpc_cidr" {
  description = "IPv4 CIDR block assigned to the VPC"
  type        = string

  validation {
    condition     = can(cidrhost(var.vpc_cidr, 0)) && try(tonumber(split("/", var.vpc_cidr)[1]) >= 8 && tonumber(split("/", var.vpc_cidr)[1]) <= 24, false)
    error_message = "vpc_cidr must be a valid IPv4 CIDR block with a prefix length between /8 and /24."
  }
}

variable "public_subnet_cidrs" {
  description = "IPv4 CIDR blocks for the public subnets, one per availability zone, in the same order as availability_zones"
  type        = list(string)

  validation {
    condition     = alltrue([for cidr in var.public_subnet_cidrs : can(cidrhost(cidr, 0))])
    error_message = "Every public_subnet_cidrs entry must be a valid IPv4 CIDR block."
  }
}

variable "private_subnet_cidrs" {
  description = "IPv4 CIDR blocks for the private subnets, one per availability zone, in the same order as availability_zones"
  type        = list(string)

  validation {
    condition     = alltrue([for cidr in var.private_subnet_cidrs : can(cidrhost(cidr, 0))])
    error_message = "Every private_subnet_cidrs entry must be a valid IPv4 CIDR block."
  }
}

variable "availability_zones" {
  description = "Explicit availability zone names. When empty the first az_count available zones in the region are selected."
  type        = list(string)
  default     = []

  validation {
    condition     = length(var.availability_zones) == 0 || length(var.availability_zones) >= var.az_count
    error_message = "availability_zones must be empty (automatic selection) or contain at least az_count entries."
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

  validation {
    condition     = length(var.public_subnet_cidrs) == var.az_count && length(var.private_subnet_cidrs) == var.az_count
    error_message = "public_subnet_cidrs and private_subnet_cidrs must both contain exactly az_count entries."
  }
}

variable "enable_s3_gateway_endpoint" {
  description = "Creates a free S3 gateway endpoint associated to every route table so private subnets can reach S3 without NAT"
  type        = bool
  default     = false
}

variable "tags" {
  description = "Additional tags merged into every resource. Project and Environment tags are applied by the provider default_tags."
  type        = map(string)
  default     = {}

  validation {
    condition     = !contains(keys(var.tags), "Name")
    error_message = "The Name tag is managed by this module and must not be set in tags."
  }
}
