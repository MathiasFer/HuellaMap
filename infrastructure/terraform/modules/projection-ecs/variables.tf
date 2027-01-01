variable "service" {
  type = string
}
variable "name" {
  type = string
}
variable "region" {
  type = string
}
variable "config" {
  type = object({
    image_digest         = string
    execution_role_arn   = string
    database_user        = string
    external_migrations  = optional(bool, false)
    database_secret_arn  = string
    kafka_bootstrap      = string
    consumer_enabled     = optional(bool, false)
    cors_origins         = set(string)
    desired_count        = number
    cpu                  = number
    memory               = number
    elasticsearch_url    = optional(string)
    elasticsearch_user   = optional(string)
    elasticsearch_secret = optional(string)
    elasticsearch_ca_arn = optional(string)
    elasticsearch_port   = optional(number, 9200)
    # Kafka mutual TLS: SSM parameter ARNs (SecureString) of the PEM CA, client certificate and key.
    kafka_tls = optional(object({
      ca_arn          = string
      certificate_arn = string
      key_arn         = string
      port            = optional(number, 9094)
    }))
  })
  validation {
    condition = var.config.kafka_tls == null || alltrue([
      for arn in [var.config.kafka_tls.ca_arn, var.config.kafka_tls.certificate_arn, var.config.kafka_tls.key_arn] : can(regex("^arn:aws:ssm:[a-z0-9-]+:[0-9]{12}:parameter/", arn))
    ])
    error_message = "kafka_tls values must be SSM parameter ARNs."
  }
}
variable "repository_url" {
  type = string
}
variable "vpc_id" {
  type = string
}
variable "subnet_ids" {
  type = list(string)
}
variable "origin_listener_arn" {
  type = string
}
variable "origin_sg_id" {
  type = string
}
variable "paths" {
  type = set(string)
}
variable "issuer" {
  type = string
}
variable "rds_host" {
  type = string
}
variable "rds_sg_id" {
  type = string
}
variable "data_sg_id" {
  type = string
}
variable "kafka_port" {
  type = number
}
variable "tags" {
  type = map(string)
}
variable "cluster_arn" {
  type = string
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
