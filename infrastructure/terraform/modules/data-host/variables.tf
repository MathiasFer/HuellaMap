variable "project_name" {
  type = string
}
variable "environment" {
  type = string
}
variable "region" {
  type = string
}
variable "subnet_id" {
  description = "Public subnet: the host needs outbound HTTPS and there is no NAT gateway. Nothing is reachable from the internet."
  type        = string
}
variable "security_group_id" {
  type = string
}
variable "rds_host" {
  description = "Private RDS endpoint used by n8n."
  type        = string
}
variable "config" {
  type = object({
    private_ip            = string
    ami_id                = string
    instance_profile_name = string
    rds_ca_sha256         = string
    n8n_image             = string
    instance_type         = string
    volume_gib            = number
    # RabbitMQ, MongoDB and temporary S3 credentials for the services of HM-68, limited to prefixes of this bucket.
    messaging = optional(object({
      bucket   = string
      role_arn = string
    }))
  })
  validation {
    condition = (
      can(cidrhost("${var.config.private_ip}/32", 0)) &&
      can(regex("^ami-[0-9a-f]+$", var.config.ami_id)) &&
      length(var.config.instance_profile_name) > 0 &&
      can(regex("^[a-f0-9]{64}$", var.config.rds_ca_sha256)) &&
      can(regex("@sha256:[a-f0-9]{64}$", var.config.n8n_image)) &&
      var.config.volume_gib >= 20
    )
    error_message = "Set a private IPv4 address, an AMI, an existing instance profile, the RDS CA checksum, an n8n image pinned by digest and at least 20 GiB."
  }
}
variable "volume_id" {
  description = "Existing data volume. When null, this module creates and owns it."
  type        = string
  default     = null
}
variable "tags" {
  type    = map(string)
  default = {}
}
