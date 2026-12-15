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
  description = "Identifier of the VPC that hosts the target groups"
  type        = string

  validation {
    condition     = length(var.vpc_id) > 0
    error_message = "vpc_id must not be empty."
  }
}

variable "public_subnet_ids" {
  description = "Public subnet identifiers where the internet facing load balancer nodes are created. Requires at least two availability zones."
  type        = list(string)

  validation {
    condition     = length(var.public_subnet_ids) >= 2
    error_message = "An Application Load Balancer requires at least two subnets in different availability zones."
  }
}

variable "alb_security_group_id" {
  description = "Identifier of the security group attached to the load balancer"
  type        = string

  validation {
    condition     = length(var.alb_security_group_id) > 0
    error_message = "alb_security_group_id must not be empty."
  }
}

variable "target_groups" {
  description = "Target groups exposed by the load balancer, keyed by service name. Keys become part of the target group name and must stay short."
  type = map(object({
    port                      = optional(number, 8080)
    protocol                  = optional(string, "HTTP")
    target_type               = optional(string, "instance")
    health_check_path         = optional(string, "/")
    health_check_port         = optional(string, "traffic-port")
    health_check_matcher      = optional(string, "200-399")
    health_check_interval     = optional(number, 30)
    health_check_timeout      = optional(number, 5)
    healthy_threshold_count   = optional(number, 2)
    unhealthy_threshold_count = optional(number, 3)
    deregistration_delay      = optional(number, 30)
  }))

  validation {
    condition     = length(var.target_groups) > 0 || var.default_action == "fixed-response"
    error_message = "Define a target group when the default action forwards traffic."
  }

  validation {
    condition     = alltrue([for key in keys(var.target_groups) : can(regex("^[a-z0-9-]{1,16}$", key))])
    error_message = "target_groups keys must be lowercase alphanumeric characters with optional hyphens, between 1 and 16 characters."
  }

  validation {
    condition     = alltrue([for key in keys(var.target_groups) : length("${var.project_name}-${var.environment}-${key}-tg") <= 32])
    error_message = "The composed target group name must not exceed the 32 character AWS limit. Shorten project_name, environment or the target_groups keys."
  }

  validation {
    condition     = alltrue([for tg in values(var.target_groups) : contains(["HTTP", "HTTPS"], tg.protocol)])
    error_message = "Every target group protocol must be HTTP or HTTPS."
  }

  validation {
    condition     = alltrue([for tg in values(var.target_groups) : contains(["instance", "ip", "lambda", "alb"], tg.target_type)])
    error_message = "Every target group target_type must be instance, ip, lambda or alb."
  }

  validation {
    condition     = alltrue([for tg in values(var.target_groups) : tg.health_check_timeout < tg.health_check_interval])
    error_message = "health_check_timeout must be lower than health_check_interval for every target group."
  }
}

variable "default_target_group_key" {
  description = "Key of the target group used by the listener default action when default_action is forward"
  type        = string
  default     = "app"

  validation {
    condition     = var.default_action != "forward" || contains(keys(var.target_groups), var.default_target_group_key)
    error_message = "default_target_group_key must exist in target_groups."
  }
}

variable "default_action" {
  description = "Default action of the listeners. fixed-response returns HTTP 200 until application targets exist, forward routes traffic to default_target_group_key."
  type        = string
  default     = "fixed-response"

  validation {
    condition     = contains(["fixed-response", "forward"], var.default_action)
    error_message = "default_action must be fixed-response or forward."
  }
}

variable "http_listener_port" {
  description = "TCP port of the HTTP listener"
  type        = number
  default     = 80

  validation {
    condition     = var.http_listener_port >= 1 && var.http_listener_port <= 65535
    error_message = "http_listener_port must be a valid TCP port number."
  }
}

variable "listener_rules" {
  description = "Listener rules evaluated before the default action, keyed by rule name. Used by a reverse proxy or per service routing."
  type = map(object({
    priority         = number
    target_group_key = string
    host_headers     = optional(list(string), [])
    path_patterns    = optional(list(string), [])
  }))
  default = {}

  validation {
    condition     = alltrue([for rule in values(var.listener_rules) : rule.priority >= 1 && rule.priority <= 50000])
    error_message = "Every listener rule priority must be between 1 and 50000."
  }

  validation {
    condition     = alltrue([for rule in values(var.listener_rules) : contains(keys(var.target_groups), rule.target_group_key)])
    error_message = "Every listener rule target_group_key must exist in target_groups."
  }

  validation {
    condition     = alltrue([for rule in values(var.listener_rules) : length(rule.host_headers) > 0 || length(rule.path_patterns) > 0])
    error_message = "Every listener rule requires at least one host header or path pattern condition."
  }
}

variable "https_enabled" {
  description = "Creates the HTTPS listener. Requires certificate_arn from ACM once the domain is available."
  type        = bool
  default     = false

  validation {
    condition     = !var.https_enabled || can(regex("^arn:aws[a-z-]*:acm:", var.certificate_arn))
    error_message = "https_enabled requires certificate_arn pointing to an ACM certificate in the same region."
  }
}

variable "https_listener_port" {
  description = "TCP port of the HTTPS listener"
  type        = number
  default     = 443

  validation {
    condition     = var.https_listener_port >= 1 && var.https_listener_port <= 65535
    error_message = "https_listener_port must be a valid TCP port number."
  }
}

variable "certificate_arn" {
  description = "ACM certificate ARN used by the HTTPS listener. Empty until the domain is available."
  type        = string
  default     = null
}

variable "tls_policy" {
  description = "SSL security policy applied to the HTTPS listener"
  type        = string
  default     = "ELBSecurityPolicy-TLS13-1-2-2021-06"
}

variable "enable_deletion_protection" {
  description = "Prevents accidental deletion of the load balancer. Recommended only for production."
  type        = bool
  default     = false
}

variable "idle_timeout" {
  description = "Idle connection timeout in seconds"
  type        = number
  default     = 60

  validation {
    condition     = var.idle_timeout >= 1 && var.idle_timeout <= 4000
    error_message = "idle_timeout must be between 1 and 4000 seconds."
  }
}

variable "drop_invalid_header_fields" {
  description = "Drops HTTP requests with invalid header fields instead of routing them"
  type        = bool
  default     = true
}

variable "tags" {
  description = "Additional tags merged into every resource. Name and Tier tags are managed by this module."
  type        = map(string)
  default     = {}

  validation {
    condition     = !contains(keys(var.tags), "Name")
    error_message = "The Name tag is managed by this module and must not be set in tags."
  }
}
