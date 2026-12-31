variable "postgres_rds" {
  description = "Private PostgreSQL RDS for the selected environment."
  type = object({
    engine_version        = string
    instance_class        = string
    storage_gib           = optional(number, 20)
    backup_retention_days = optional(number, 7)
    multi_az              = optional(bool, false)
    final_snapshot_suffix = optional(string, "final-v1")
    snapshot_identifier   = optional(string)
    disposable            = optional(bool, false)
    deletion_protection   = optional(bool, true)
  })
  default = null
  validation {
    condition     = var.postgres_rds == null ? true : !var.postgres_rds.disposable || var.environment == "qa"
    error_message = "Only the qa database can be disposable."
  }
}

module "postgres_rds" {
  count              = var.postgres_rds == null ? 0 : 1
  source             = "../../modules/postgres-rds"
  name               = "${var.project_name}-${var.environment}-postgres"
  vpc_id             = local.network.vpc_id
  private_subnet_ids = local.network.private_subnet_ids
  config             = var.postgres_rds
  tags               = var.extra_tags

  application_security_group_ids = merge(
    { for sg in aws_security_group.qa_identity : "identity" => sg.id },
    { for sg in aws_security_group.database_bootstrap : "bootstrap" => sg.id },
    { for sg in aws_security_group.database_bastion : "database-bastion" => sg.id },
    var.data_host == null ? {} : { data = module.security.data_security_group_id },
  )

  depends_on = [terraform_data.account_guard, terraform_data.clean_ecs_bootstrap]
}

output "postgres_rds_address" {
  description = "Private RDS endpoint. A null output means the RDS target is disabled."
  value       = one(module.postgres_rds[*].address)
}
