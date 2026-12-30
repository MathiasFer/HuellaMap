variable "config" {
  type = object({
    issuer             = string
    origin_server_name = string
    rate_limit         = number
    burst_limit        = number
    log_retention_days = number
  })

  validation {
    condition = (
      can(regex("^https://[a-zA-Z0-9.-]+/auth/realms/huellamap$", var.config.issuer)) &&
      can(regex("^[a-zA-Z0-9.-]+\\.[a-zA-Z]{2,}$", var.config.origin_server_name)) &&
      var.config.rate_limit > 0 && var.config.burst_limit >= 1 &&
      floor(var.config.burst_limit) == var.config.burst_limit
    )
    error_message = "Provide a canonical HuellaMap HTTPS issuer, ALB certificate hostname and positive throttling limits."
  }
}

variable "name" {
  type = string
}

variable "environment" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "private_subnet_ids" {
  type = list(string)
}

variable "certificate_arn" {
  type = string
}

variable "app_security_group_id" {
  type = string
}

variable "tags" {
  type = map(string)
}
variable "projection_routes" {
  description = "Opt-in read routes for deployed projection services on the existing private listener."
  type        = set(string)
  default     = []

  validation {
    condition     = alltrue([for service in var.projection_routes : contains(["search", "analytics", "map"], service)])
    error_message = "Projection routes support only Search, Analytics and Map."
  }
}

variable "legacy_origin" {
  description = "Keep the legacy EC2 target and its security rules."
  type        = bool
  default     = true
}
