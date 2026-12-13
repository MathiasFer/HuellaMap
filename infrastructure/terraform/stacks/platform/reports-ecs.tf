variable "reports_ecs" {
  description = "Optional Reports-only Fargate service. The ALB listener has no inbound security group rule."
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
    parked_command_sha256  = optional(string)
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
    condition     = var.reports_ecs == null ? true : contains(["synthetic", "application"], var.reports_ecs.mode)
    error_message = "Use the dedicated Reports intermediary input for QA broker mode."
  }
}

module "reports_ecs" {
  count  = var.reports_ecs == null ? 0 : 1
  source = "../../modules/reports-ecs"

  name                    = "${var.project_name}-${var.environment}-reports"
  environment             = var.environment
  account_id              = var.expected_account_id
  region                  = var.aws_region
  repository_url          = module.ecr.repository_urls["reports-service"]
  config                  = var.reports_ecs
  vpc_id                  = module.networking.vpc_id
  public_subnet_ids       = module.networking.public_subnet_ids
  alb_arn                 = module.load_balancer.load_balancer_arn
  alb_security_group_id   = module.security.alb_security_group_id
  closed_listener_port    = 18080
  open_alb_listener_ports = var.alb_listener_ports
  data_security_group_id  = module.security.data_security_group_id
  data_ports              = [var.data_postgres_port, var.data_kafka_port]
  tags                    = var.extra_tags
  depends_on              = [terraform_data.account_guard]
}

output "reports_ecs" {
  description = "Pilot ECS names and target group ARN, or null when disabled."
  value       = one(module.reports_ecs[*].pilot)
}
