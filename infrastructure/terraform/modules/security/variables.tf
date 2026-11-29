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

variable "vpc_id" {
  description = "Identifier of the VPC that owns the security groups"
  type        = string

  validation {
    condition     = length(var.vpc_id) > 0
    error_message = "vpc_id must not be empty."
  }
}

variable "alb_ingress_cidr_blocks" {
  description = "IPv4 CIDR blocks allowed to reach the load balancer listeners"
  type        = list(string)
  default     = ["0.0.0.0/0"]

  validation {
    condition     = length(var.alb_ingress_cidr_blocks) > 0
    error_message = "alb_ingress_cidr_blocks must contain at least one CIDR block."
  }
}

variable "alb_listener_ports" {
  description = "TCP ports exposed by the load balancer listeners"
  type        = list(number)
  default     = [80, 443]

  validation {
    condition     = alltrue([for port in var.alb_listener_ports : port >= 1 && port <= 65535])
    error_message = "alb_listener_ports must contain valid TCP port numbers."
  }
}

variable "app_ports" {
  description = "TCP ports of the application tier, reachable only from the load balancer security group"
  type        = list(number)
  default     = [8080]

  validation {
    condition     = length(var.app_ports) > 0 && alltrue([for port in var.app_ports : port >= 1 && port <= 65535])
    error_message = "app_ports must contain at least one valid TCP port number."
  }
}

variable "data_ports" {
  description = "TCP ports of the data tier, reachable only from the application security group"
  type        = list(number)
  default     = [5432, 9200, 9092]

  validation {
    condition     = length(var.data_ports) > 0 && alltrue([for port in var.data_ports : port >= 1 && port <= 65535])
    error_message = "data_ports must contain at least one valid TCP port number."
  }
}

variable "app_egress_cidr_blocks" {
  description = "IPv4 CIDR blocks the application tier may reach over HTTPS for package and registry traffic"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "data_egress_cidr_blocks" {
  description = "IPv4 CIDR blocks the data tier may reach over HTTPS for package repositories, container images and AWS APIs"
  type        = list(string)
  default     = ["0.0.0.0/0"]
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
