variable "name" {
  type = string
}
variable "region" {
  type = string
}
variable "cluster_arn" {
  type = string
}
variable "vpc_id" {
  type = string
}
variable "subnet_ids" {
  type = list(string)
}
variable "execution_role_arn" {
  type = string
}
variable "cpu" {
  type = number
}
variable "memory" {
  type = number
}
variable "desired_count" {
  description = "Null only defines the task, which something else starts. It then has no ECS service."
  type        = number
  default     = null
}
variable "containers" {
  description = "Containers of the task. Those with launch use launch.sh, for the Python images. The one with http receives the requests on port 8080."
  type = list(object({
    name        = string
    image       = string
    command     = optional(list(string))
    launch      = optional(bool, false)
    http        = optional(bool, false)
    essential   = optional(bool, true)
    after       = optional(string)
    environment = optional(map(string), {})
    secrets     = optional(map(string), {})
  }))
  validation {
    condition     = alltrue([for item in var.containers : can(regex("@sha256:[a-f0-9]{64}$", item.image)) && (!item.launch || item.command != null)])
    error_message = "Every image needs its digest, and a launched container needs its command."
  }
  validation {
    condition     = alltrue(flatten([for item in var.containers : [for arn in values(item.secrets) : can(regex("^arn:aws:ssm:[a-z0-9-]+:[0-9]{12}:parameter/", arn))]]))
    error_message = "Secrets must be SSM parameters."
  }
}
variable "storage" {
  description = "Sidecar with temporary S3 credentials from the data host. The task never has an AWS role."
  type = object({
    image           = string
    url             = string
    ca_arn          = string
    certificate_arn = string
    key_arn         = string
  })
  default = null
}
variable "peers" {
  description = "Security groups that the task can reach, each one only on its port. The rule of the other side is also created here."
  type = map(object({
    security_group_id = string
    port              = number
  }))
  default = {}
}
variable "public_ports" {
  description = "Outbound ports to the internet. There is no NAT gateway, so the tasks use the public subnets, without any inbound rule from it."
  type        = set(number)
  default     = [443]
}
variable "http" {
  description = "Rules of the private load balancer behind the HTTP API. Null for a task without requests."
  type = object({
    listener_arn      = string
    security_group_id = string
    health_path       = string
    rules = map(object({
      paths   = list(string)
      methods = list(string)
    }))
  })
  default = null
  validation {
    condition     = var.http == null ? true : alltrue([for rule in var.http.rules : length(rule.paths) + length(rule.methods) <= 5])
    error_message = "A rule of the load balancer admits five values, between paths and methods."
  }
}
variable "tags" {
  type    = map(string)
  default = {}
}
