variable "postgres_rds_rehearsal_from_data_host" {
  description = "Temporarily permit native backup transfer from the QA data host to the private RDS rehearsal target."
  type        = bool
  default     = false
}

variable "postgres_rds" {
  description = "Opt-in PostgreSQL RDS target for QA. Existing service connections remain separate."
  type = object({
    engine_version        = string
    instance_class        = string
    storage_gib           = optional(number, 20)
    backup_retention_days = optional(number, 7)
    multi_az              = optional(bool, false)
    final_snapshot_suffix = optional(string, "final-v1")
  })
  default = null
}

resource "terraform_data" "postgres_rds_guard" {
  count = var.postgres_rds == null ? 0 : 1

  lifecycle {
    precondition {
      condition     = var.environment == "qa" && var.expected_account_id == "485209667102" && var.aws_region == "us-east-1"
      error_message = "RDS activation is currently approved only for HuellaMap QA in us-east-1."
    }
  }
}

module "postgres_rds" {
  count              = var.postgres_rds == null ? 0 : 1
  source             = "../../modules/postgres-rds"
  name               = "${var.project_name}-${var.environment}-postgres"
  vpc_id             = module.networking.vpc_id
  private_subnet_ids = module.networking.private_subnet_ids
  config             = var.postgres_rds
  tags               = var.extra_tags

  application_security_group_ids = merge(
    { ec2_application = module.security.app_security_group_id },
    { for sg in aws_security_group.identity_pilot : "ecs_identity" => sg.id },
    { for sg in aws_security_group.qa_identity : "ecs_identity_live" => sg.id },
    { for sg in aws_security_group.reports_real_pilot : "ecs_reports" => sg.id },
    var.postgres_rds_rehearsal_from_data_host ? { rehearsal_data_host = module.security.data_security_group_id } : {},
  )

  depends_on = [terraform_data.account_guard, terraform_data.postgres_rds_guard]
}

output "postgres_rds_address" {
  description = "Private RDS endpoint. A null output means the RDS target is disabled."
  value       = one(module.postgres_rds[*].address)
}
