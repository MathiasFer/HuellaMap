variable "reports_http_api" {
  description = "Optional Reports HTTP API with a private TLS origin."
  type = object({
    issuer             = string
    origin_server_name = string
    rate_limit         = optional(number, 5)
    burst_limit        = optional(number, 10)
    log_retention_days = optional(number, 7)
  })
  default = null
}

module "reports_http_api" {
  count  = var.reports_http_api == null ? 0 : 1
  source = "../../modules/reports-http-api"

  name                  = "${var.project_name}-${var.environment}-reports"
  legacy_origin         = false
  environment           = var.environment
  config                = var.reports_http_api
  vpc_id                = local.network.vpc_id
  private_subnet_ids    = local.network.private_subnet_ids
  certificate_arn       = var.lb_certificate_arn
  app_security_group_id = module.security.app_security_group_id
  tags                  = var.extra_tags
  projection_routes     = toset([for service, config in var.projection_ecs : service if config.expose])
  integration_routes = toset(concat(
    [for service in keys(var.integration_ecs) : service if service != "scraper"],
    var.events.external_reports ? ["external-posts"] : [],
  ))

  depends_on = [terraform_data.account_guard]
}

output "reports_http_api_url" {
  description = "Default execute-api HTTPS endpoint for Reports."
  value       = one(module.reports_http_api[*].url)
}
