# AWS Academy only offers LabRole and does not allow creating roles. Using it in PROD must be a visible decision.
# It stays limited to ECS execution (pulling images, reading secrets, writing logs) and to host profiles. No task
# has a task role, so application containers receive no AWS credentials.
variable "academy_lab_role" {
  description = "Accept LabRole and LabInstanceProfile in PROD because the account belongs to AWS Academy."
  type        = bool
  default     = false
}

resource "terraform_data" "academy_guard" {
  lifecycle {
    precondition {
      condition = var.environment == "qa" || var.academy_lab_role || (var.storage_broker == null && !contains([
        for role in concat(
          [try(var.identity_ecs.execution_role_arn, ""), try(var.reports_ecs_intermediary.execution_role_arn, ""), try(var.database_bootstrap.execution_role_arn, "")],
          [for config in values(var.projection_ecs) : config.execution_role_arn]
        ) : basename(role)
      ], "LabRole"))
      error_message = "PROD would use the shared LabRole. Set academy_lab_role = true only for an AWS Academy account."
    }
  }
}
