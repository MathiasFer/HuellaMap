variable "name" {
  type = string
}
variable "vpc_id" {
  type = string
}
variable "private_subnet_ids" {
  type = list(string)
  validation {
    condition     = length(distinct(var.private_subnet_ids)) >= 2
    error_message = "Supply private subnets spanning at least two Availability Zones."
  }
}
variable "application_security_group_ids" {
  type = map(string)
}
variable "tags" {
  type    = map(string)
  default = {}
}
variable "config" {
  type = object({
    engine_version        = string
    instance_class        = string
    storage_gib           = number
    backup_retention_days = number
    multi_az              = bool
    final_snapshot_suffix = string
  })
  validation {
    condition = (
      can(regex("^16([.][0-9]+)?$", var.config.engine_version)) &&
      var.config.storage_gib >= 20 && floor(var.config.storage_gib) == var.config.storage_gib &&
      var.config.backup_retention_days >= 1 && var.config.backup_retention_days <= 35 &&
      floor(var.config.backup_retention_days) == var.config.backup_retention_days &&
      can(regex("^[a-z0-9]+(-[a-z0-9]+)*$", var.config.final_snapshot_suffix))
    )
    error_message = "Use PostgreSQL 16, integer storage of at least 20 GiB, 1–35 days of backups and a valid final snapshot suffix."
  }
}
