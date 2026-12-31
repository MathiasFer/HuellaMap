# AWS Academy only offers LabRole and LabInstanceProfile and does not allow creating roles. They are much broader
# than any part needs, so QA and PROD follow the same rule: nothing uses them unless this decision is explicit.
# They stay limited to ECS execution (pulling images, reading secrets, writing logs) and to the hosts. No task has a
# task role, so application containers receive no AWS credentials of the role. The services of HM-68 that need S3 get
# sessions of one hour limited to their prefix, from the data host. The two exceptions are off by default: the scheduler
# of the scraper only starts its task, and the image Lambda can only run with LabRole.
variable "academy_lab_role" {
  description = "Accept LabRole and LabInstanceProfile because the account belongs to AWS Academy."
  type        = bool
  default     = false
}

locals {
  # Every role and instance profile that this stack can use.
  shared_identities = compact(concat(
    [
      try(var.identity_ecs.execution_role_arn, ""),
      try(var.reports_ecs_intermediary.execution_role_arn, ""),
      try(var.database_bootstrap.execution_role_arn, ""),
      try(var.web_ecs.execution_role_arn, ""),
      try(var.storage_broker.role_name, ""),
      try(var.storage_broker.instance_profile_name, ""),
      try(var.data_host.instance_profile_name, ""),
      try(coalesce(var.data_host.messaging_role_arn, ""), ""),
      try(var.scraper_schedule.scheduler_role_arn, ""),
      try(var.image_lambda.role_arn, ""),
    ],
    [for config in values(var.projection_ecs) : config.execution_role_arn],
    [for config in values(var.integration_ecs) : config.execution_role_arn],
  ))
}

resource "terraform_data" "academy_guard" {
  lifecycle {
    precondition {
      condition     = var.academy_lab_role || !anytrue([for name in local.shared_identities : contains(["LabRole", "LabInstanceProfile"], basename(name))])
      error_message = "This plan uses LabRole or LabInstanceProfile. Set academy_lab_role = true only for an AWS Academy account."
    }
    precondition {
      condition     = try(var.reports_ecs_intermediary.task_role_arn, null) == null
      error_message = "Application tasks never receive an AWS role."
    }
  }
}
