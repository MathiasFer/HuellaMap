variable "reports_ecs_intermediary" {
  description = "QA intermediary-backed Reports service and controlled forwarding."
  type = object({
    mode                   = string
    image_digest           = string
    execution_role_arn     = string
    task_role_arn          = optional(string)
    cpu                    = optional(number, 512)
    memory                 = optional(number, 2048)
    desired_count          = optional(number, 1)
    log_retention_days     = optional(number, 14)
    environment            = optional(map(string), {})
    secrets                = optional(map(string), {})
    synthetic_load_seconds = optional(number, 0)
    forward_reports        = optional(bool, false)
    intermediary = optional(object({
      origin                = string
      security_group_id     = string
      rds_security_group_id = string
      renewer_image         = string
      rds_ca_sha256         = string
    }))
    autoscaling = optional(object({
      scale_out_cooldown = optional(number, 60)
      scale_in_cooldown  = optional(number, 180)
    }))
  })
  default = null
  validation {
    condition     = var.reports_ecs_intermediary == null ? true : var.reports_ecs_intermediary.mode == "intermediary"
    error_message = "Use intermediary mode for this QA service."
  }
}

locals {
  qa_reports_writers = var.reports_ecs_intermediary == null ? {} : (
    var.reports_ecs_intermediary.mode == "intermediary" && var.reports_ecs_intermediary.desired_count > 0 ? { live = true } : {}
  )
}

data "aws_ssm_parameter" "qa_reports_compute" {
  for_each = { for key, config in local.qa_reports_writers : key => config if var.qa_ecs_require_ec2_fence }
  name     = "/huellamap/qa/compute/activation/reports-service"
}

resource "terraform_data" "qa_reports_writer_guard" {
  for_each = local.qa_reports_writers
  lifecycle {
    precondition {
      condition     = !var.qa_ecs_require_ec2_fence ? true : data.aws_ssm_parameter.qa_reports_compute[each.key].value == "ecs"
      error_message = "Fence and stop the QA Reports EC2 writer before enabling any intermediary ECS tasks."
    }
  }
}

module "reports_ecs_intermediary" {
  count  = var.reports_ecs_intermediary == null ? 0 : 1
  source = "../../modules/reports-ecs"

  name           = "${var.project_name}-${var.environment}-reports"
  environment    = var.environment
  account_id     = var.expected_account_id
  region         = var.aws_region
  repository_url = module.ecr.repository_urls["reports-service"]
  config = merge(var.reports_ecs_intermediary, {
    image_digest = lookup(var.environment == "qa" ? var.qa_release_images : {}, "reports-service", var.reports_ecs_intermediary.image_digest)
  })
  vpc_id                  = module.networking.vpc_id
  public_subnet_ids       = module.networking.public_subnet_ids
  alb_arn                 = module.load_balancer.load_balancer_arn
  alb_security_group_id   = module.security.alb_security_group_id
  closed_listener_port    = 18080
  open_alb_listener_ports = var.alb_listener_ports
  data_security_group_id  = module.security.data_security_group_id
  data_ports              = [var.data_postgres_port, var.data_kafka_port]
  tags                    = var.extra_tags
  intermediary_routes = var.reports_ecs_intermediary.mode == "intermediary" ? {
    forward                   = var.reports_ecs_intermediary.forward_reports
    public_listener_arn       = module.load_balancer.https_listener_arn
    private_listener_arn      = one(module.reports_http_api[*].origin_listener_arn)
    private_security_group_id = one(module.reports_http_api[*].origin_security_group_id)
  } : null

  depends_on = [terraform_data.account_guard, terraform_data.qa_reports_writer_guard]
}


output "reports_ecs_intermediary" {
  value = one(module.reports_ecs_intermediary[*].pilot)
}
