variable "reports_ecs_intermediary" {
  description = "QA intermediary-backed Reports service and controlled forwarding."
  type = object({
    mode                   = string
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
      origin                = optional(string)
      security_group_id     = optional(string)
      rds_security_group_id = optional(string)
      renewer_image         = optional(string)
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

module "reports_ecs_intermediary" {
  count  = var.reports_ecs_intermediary == null ? 0 : 1
  source = "../../modules/reports-ecs"

  name            = "${var.project_name}-${var.environment}-reports"
  project_name    = var.project_name
  clean_bootstrap = true

  deregistration_delay = local.deregistration_delay
  metrics              = local.observed

  academy_lab_role = var.academy_lab_role
  environment      = var.environment
  account_id       = var.expected_account_id
  region           = var.aws_region
  repository_url   = local.repository_urls["reports-service"]
  config = merge(var.reports_ecs_intermediary, {
    image_digest = lookup(var.release_images, "reports-service", null)
    events       = local.reports_events
    external     = local.reports_external
    }, {
    intermediary = merge(
      var.reports_ecs_intermediary.intermediary,
      local.storage_broker_intermediary == null ? {} : local.storage_broker_intermediary,
      { rds_security_group_id = one(module.postgres_rds[*].security_group_id) },
    )
    secrets = merge(
      var.reports_ecs_intermediary.secrets,
      try(module.storage_broker[0].reports_secrets, {}),
    )
    environment = merge(var.reports_ecs_intermediary.environment, {
      REPORTS_DB_URL                      = "jdbc:postgresql://${one(module.postgres_rds[*].address)}:5432/reports?sslmode=verify-full&sslrootcert=/tmp/reports-rds.pem"
      REPORTS_STORAGE_BROKER_SIGNING_HOST = "${coalesce(var.photo_bucket_name, "disabled")}.s3.${var.aws_region}.amazonaws.com"
    })
  })
  vpc_id                 = local.network.vpc_id
  public_subnet_ids      = local.network.public_subnet_ids
  alb_arn                = module.load_balancer.load_balancer_arn
  alb_security_group_id  = module.security.alb_security_group_id
  data_security_group_id = module.security.data_security_group_id
  data_ports             = [var.data_postgres_port, var.data_kafka_port]
  tags                   = var.extra_tags
  intermediary_routes = var.reports_ecs_intermediary.mode == "intermediary" ? {
    forward                   = var.reports_ecs_intermediary.forward_reports
    public_hostname           = local.qa_identity_origin
    public_listener_arn       = module.load_balancer.https_listener_arn
    private_listener_arn      = one(module.reports_http_api[*].origin_listener_arn)
    private_security_group_id = one(module.reports_http_api[*].origin_security_group_id)
  } : null

  depends_on = [terraform_data.account_guard, terraform_data.clean_ecs_bootstrap]
}


output "reports_ecs_intermediary" {
  value = one(module.reports_ecs_intermediary[*].pilot)
}
