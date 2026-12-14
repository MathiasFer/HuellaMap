variable "name" {
  description = "Neutral resource name used for the NLB, hosts and target group."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,29}$", var.name))
    error_message = "name must be lowercase alphanumeric with hyphens and at most 30 characters."
  }
}

variable "environment" {
  description = "Environment name used for tagging and guardrails."
  type        = string

  validation {
    condition     = contains(["qa", "prod"], var.environment)
    error_message = "environment must be qa or prod."
  }
}

variable "account_id" {
  description = "AWS account that owns the module resources."
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "account_id must be a 12 digit AWS account ID."
  }
}

variable "region" {
  description = "AWS region used by the broker and its SSM parameters."
  type        = string
}

variable "partition" {
  description = "AWS partition for ARN construction."
  type        = string
  default     = "aws"

  validation {
    condition     = contains(["aws", "aws-cn", "aws-us-gov"], var.partition)
    error_message = "partition must be aws, aws-cn or aws-us-gov."
  }
}

variable "vpc_id" {
  description = "VPC that contains both broker subnets."
  type        = string
}

variable "vpc_cidr" {
  description = "VPC CIDR used for the DNS egress rule."
  type        = string

  validation {
    condition     = can(cidrhost(var.vpc_cidr, 0))
    error_message = "vpc_cidr must be a valid IPv4 CIDR block."
  }
}

variable "subnet_ids" {
  description = "Exactly two subnets in distinct Availability Zones. Both hosts and the NLB use them."
  type        = list(string)

  validation {
    condition     = length(var.subnet_ids) == 2 && length(distinct(var.subnet_ids)) == 2
    error_message = "subnet_ids must contain exactly two distinct subnet IDs."
  }
}

variable "ami_id" {
  description = "Amazon Linux 2023 compatible AMI used by both broker hosts."
  type        = string

  validation {
    condition     = can(regex("^ami-[0-9a-f]+$", var.ami_id))
    error_message = "ami_id must be an AMI ID."
  }
}

# AWS Academy does not allow creating roles. The hosts use the existing one, and the broker only receives a
# 15-minute session limited to the photo prefix (credential_agent.py). Its service cannot reach the metadata.
variable "instance_profile_name" {
  description = "Existing instance profile of the hosts."
  type        = string
  default     = "LabInstanceProfile"
}

variable "role_name" {
  description = "Existing role of that profile, which must be able to assume itself with a session policy."
  type        = string
  default     = "LabRole"
}

variable "instance_type" {
  description = "Broker host instance type."
  type        = string
  default     = "t3.medium"
}

variable "root_volume_size" {
  description = "Encrypted broker root volume size in GiB."
  type        = number
  default     = 16

  validation {
    condition     = var.root_volume_size >= 8 && var.root_volume_size <= 100
    error_message = "root_volume_size must be between 8 and 100 GiB."
  }
}

variable "bucket_name" {
  description = "Private photo bucket the broker may access."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$", var.bucket_name))
    error_message = "bucket_name must be a valid S3 bucket name."
  }
}

variable "object_prefix" {
  description = "Only object keys under this prefix are allowed."
  type        = string
  default     = "report-images/"

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9/_-]*/$", var.object_prefix)) && !strcontains(var.object_prefix, "..")
    error_message = "object_prefix must be a lowercase key prefix ending in a slash without parent traversal."
  }
}

variable "certificate_parameter_prefix" {
  description = "SSM Parameter Store prefix used for the broker CA and Reports bootstrap identity."
  type        = string

  validation {
    condition     = can(regex("^/[a-zA-Z0-9_.-]+(/[a-zA-Z0-9_.-]+)*$", var.certificate_parameter_prefix))
    error_message = "certificate_parameter_prefix must be an absolute SSM parameter path without a trailing slash."
  }
}

variable "reports_secret_parameter_prefix" {
  description = "SSM prefix where the primary broker publishes the BROKER_* parameters consumed by Reports. Defaults to certificate_parameter_prefix/reports."
  type        = string
  default     = null

  validation {
    condition     = var.reports_secret_parameter_prefix == null || can(regex("^/[a-zA-Z0-9_.-]+(/[a-zA-Z0-9_.-]+)*$", var.reports_secret_parameter_prefix))
    error_message = "reports_secret_parameter_prefix must be null or an absolute SSM parameter path without a trailing slash."
  }
}

variable "renewer_image" {
  description = "Immutable image used by the Reports certificate renewer sidecar."
  type        = string

  validation {
    condition     = can(regex("^[^[:space:]]+@sha256:[0-9a-f]{64}$", var.renewer_image))
    error_message = "renewer_image must be pinned by sha256 digest."
  }
}

variable "client_security_group_id" {
  description = "Optional Reports task security group allowed to reach the NLB on 8443."
  type        = string
  default     = null

  validation {
    condition     = var.client_security_group_id == null || can(regex("^sg-[0-9a-f]+$", var.client_security_group_id))
    error_message = "client_security_group_id must be null or a security group ID."
  }
}

variable "associate_public_ip_address" {
  description = "Assign public IPv4 addresses so the hosts can reach S3 and SSM without NAT."
  type        = bool
  default     = true
}

variable "tags" {
  description = "Additional tags merged into every resource."
  type        = map(string)
  default     = {}
}
