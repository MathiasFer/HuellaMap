variable "config" {
  type = object({
    mode                   = string
    image_digest           = string
    execution_role_arn     = string
    task_role_arn          = optional(string)
    cpu                    = number
    memory                 = number
    desired_count          = number
    log_retention_days     = number
    environment            = map(string)
    secrets                = map(string)
    synthetic_load_seconds = optional(number, 0)
    parked_command_sha256  = optional(string)
    intermediary = optional(object({
      origin                = string
      security_group_id     = string
      rds_security_group_id = string
      renewer_image         = string
      rds_ca_sha256         = string
    }))
    # Null keeps every event feature off, without access to Kafka or n8n.
    events = optional(object({
      kafka_bootstrap = string
      outbox          = bool
      backfill        = bool
      n8n_webhook_url = optional(string)
    }))
    # Consumer of external posts (HM-80). Null leaves the task without access to RabbitMQ.
    external = optional(object({
      namespace = string
    }))
    autoscaling = optional(object({
      scale_out_cooldown = optional(number, 60)
      scale_in_cooldown  = optional(number, 180)
    }))
  })

  validation {
    condition = (
      var.config.synthetic_load_seconds >= 0 && var.config.synthetic_load_seconds <= 600 &&
      floor(var.config.synthetic_load_seconds) == var.config.synthetic_load_seconds
    )
    error_message = "Synthetic load duration must be a whole number from 0 to 600 seconds."
  }

  validation {
    condition = var.config.autoscaling == null ? true : alltrue([
      for seconds in [var.config.autoscaling.scale_out_cooldown, var.config.autoscaling.scale_in_cooldown] :
      seconds >= 0 && floor(seconds) == seconds
    ])
    error_message = "Scaling cooldowns must be nonnegative whole seconds."
  }

  validation {
    condition     = contains(["synthetic", "application", "intermediary"], var.config.mode)
    error_message = "Use synthetic, application or intermediary mode."
  }

  validation {
    condition     = can(regex("^sha256:[0-9a-f]{64}$", var.config.image_digest))
    error_message = "An immutable ECR image digest is required."
  }
}

variable "name" {
  type = string
}

variable "environment" {
  type = string
}

variable "account_id" {
  type = string
}

variable "region" {
  type = string
}

variable "repository_url" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "public_subnet_ids" {
  type = list(string)
}

variable "alb_arn" {
  type = string
}

variable "alb_security_group_id" {
  type = string
}

# Only the synthetic service of the previous platform stack needs its own listener.
variable "closed_listener_port" {
  type    = number
  default = null
}

variable "open_alb_listener_ports" {
  type    = list(number)
  default = []
}

variable "data_security_group_id" {
  type = string
}

variable "data_ports" {
  type = list(number)
}

variable "tags" {
  type = map(string)
}

variable "intermediary_routes" {
  description = "Existing QA public and API Gateway listeners for the intermediary workload."
  type = object({
    forward                   = bool
    public_hostname           = optional(string, "qa.huellamap.dynv6.net")
    public_listener_arn       = string
    private_listener_arn      = string
    private_security_group_id = string
  })
  default = null
}

variable "academy_lab_role" {
  description = "AWS Academy account: accept LabRole as the execution role in the clean stack. The task itself never receives a role."
  type        = bool
  default     = false
}

variable "clean_bootstrap" {
  type    = bool
  default = false
}

variable "project_name" {
  type    = string
  default = "huellamap"
}

variable "deregistration_delay" {
  description = "Seconds that the load balancer waits for the open requests of a task that stops. The default is the one of AWS."
  type        = number
  default     = 300
}

variable "metrics" {
  description = "Publish /actuator/prometheus for the METRICS_READER account. Off keeps the task definition unchanged."
  type        = bool
  default     = false
}
