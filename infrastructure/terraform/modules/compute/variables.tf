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
  description = "Deployment environment identifier used for naming, tagging and the user data message"
  type        = string
}

variable "aws_region" {
  description = "AWS region passed to the user data script for the ECR authentication check"
  type        = string
  default     = "us-east-1"
}

variable "public_subnet_ids" {
  description = "Public subnet identifiers that host the application instances. Requires at least two availability zones."
  type        = list(string)

  validation {
    condition     = length(var.public_subnet_ids) >= 2
    error_message = "The Auto Scaling Group requires at least two subnets in different availability zones."
  }
}

variable "app_security_group_id" {
  description = "Security group attached to the application instances. It must allow inbound port 8080 from the load balancer security group only."
  type        = string

  validation {
    condition     = length(var.app_security_group_id) > 0
    error_message = "app_security_group_id must not be empty."
  }
}

variable "target_group_arns" {
  description = "Target group ARNs the Auto Scaling Group registers its instances with"
  type        = list(string)

  validation {
    condition     = length(var.target_group_arns) > 0
    error_message = "At least one target group ARN is required."
  }

  validation {
    condition     = alltrue([for arn in var.target_group_arns : can(regex("^arn:aws[a-z-]*:elasticloadbalancing:", arn))])
    error_message = "Every target_group_arns entry must be a load balancer target group ARN."
  }
}

variable "instance_type" {
  description = "EC2 instance type of the application hosts. The default t3.small provides two vCPUs and 2 GiB of memory."
  type        = string
  default     = "t3.small"

  validation {
    condition     = can(regex("^[a-z0-9]+\\.[a-z0-9]+[a-z0-9-]*$", var.instance_type))
    error_message = "instance_type must be a valid EC2 instance type identifier such as t3.small."
  }
}

variable "ami_id" {
  description = "Optional AMI identifier. When null the official Amazon Linux 2023 x86_64 AMI is resolved from the public SSM parameter."
  type        = string
  default     = null

  validation {
    condition     = var.ami_id == null || can(regex("^ami-[0-9a-f]{8,17}$", var.ami_id))
    error_message = "ami_id must be null or a valid AMI identifier starting with ami-."
  }
}

variable "instance_profile_name" {
  description = "IAM instance profile attached to the instances. AWS Academy provides LabInstanceProfile."
  type        = string
  default     = "LabInstanceProfile"

  validation {
    condition     = length(var.instance_profile_name) > 0
    error_message = "instance_profile_name must not be empty."
  }
}

variable "min_size" {
  description = "Minimum number of instances kept running by the Auto Scaling Group"
  type        = number
  default     = 1

  validation {
    condition     = var.min_size >= 0 && var.min_size <= 10
    error_message = "min_size must be between 0 and 10."
  }

  validation {
    condition     = var.min_size <= var.desired_capacity && var.desired_capacity <= var.max_size
    error_message = "min_size, desired_capacity and max_size must satisfy min_size <= desired_capacity <= max_size."
  }
}

variable "desired_capacity" {
  description = "Initial number of instances. After creation the target tracking policy and deliberate scaling operations own this value."
  type        = number
  default     = 1

  validation {
    condition     = var.desired_capacity >= 0 && var.desired_capacity <= 10
    error_message = "desired_capacity must be between 0 and 10."
  }
}

variable "max_size" {
  description = "Maximum number of instances the Auto Scaling Group may grow to"
  type        = number
  default     = 2

  validation {
    condition     = var.max_size >= 1 && var.max_size <= 10
    error_message = "max_size must be between 1 and 10."
  }
}

variable "target_cpu_utilization" {
  description = "Average CPU utilization percent that drives the target tracking scaling policy"
  type        = number
  default     = 65

  validation {
    condition     = var.target_cpu_utilization >= 1 && var.target_cpu_utilization <= 100
    error_message = "target_cpu_utilization must be between 1 and 100."
  }
}

variable "health_check_grace_period" {
  description = "Seconds after launch during which ELB health check failures do not count against the instance"
  type        = number
  default     = 300

  validation {
    condition     = var.health_check_grace_period >= 60 && var.health_check_grace_period <= 3600
    error_message = "health_check_grace_period must be between 60 and 3600 seconds."
  }
}

variable "instance_warmup" {
  description = "Seconds an instance is considered warming up. Used by the Auto Scaling Group default warmup and by rolling instance refreshes."
  type        = number
  default     = 300

  validation {
    condition     = var.instance_warmup >= 60 && var.instance_warmup <= 3600
    error_message = "instance_warmup must be between 60 and 3600 seconds."
  }
}

variable "instance_refresh_enabled" {
  description = "Start a rolling instance refresh when the launch template version changes. Disabled by default because the AWS Academy SCP denies autoscaling:StartInstanceRefresh; replace instances manually as described in docs/manual-instance-replacement.md."
  type        = bool
  default     = false
}

variable "root_volume_size" {
  description = "Size of the encrypted gp3 root volume in GiB"
  type        = number
  default     = 20

  validation {
    condition     = var.root_volume_size >= 8 && var.root_volume_size <= 100
    error_message = "root_volume_size must be between 8 and 100 GiB."
  }
}

variable "associate_public_ip_address" {
  description = "Assigns a public IPv4 address to the instances. Required for outbound HTTPS while no NAT gateway exists."
  type        = bool
  default     = true
}

variable "frontend_only" {
  description = "Deploy only the web release on boot. Use for fresh ECS/RDS environments without legacy EC2 microservice markers."
  type        = bool
  default     = false
}

variable "tags" {
  description = "Additional tags merged into every resource. Name, Tier and Environment tags are managed by this module."
  type        = map(string)
  default     = {}

  validation {
    condition     = !contains(keys(var.tags), "Name")
    error_message = "The Name tag is managed by this module and must not be set in tags."
  }
}
