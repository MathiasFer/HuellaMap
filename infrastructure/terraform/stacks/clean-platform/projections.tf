variable "projection_ecs" {
  description = "Optional Search, Analytics and Map tasks. Route exposure is a separate opt-in."
  type = map(object({
    execution_role_arn   = string
    database_user        = string
    database_secret_arn  = string
    external_migrations  = optional(bool, false)
    kafka_bootstrap      = string
    cors_origins         = set(string)
    expose               = optional(bool, false)
    desired_count        = optional(number, 1)
    cpu                  = optional(number, 512)
    memory               = optional(number, 2048)
    elasticsearch_url    = optional(string)
    elasticsearch_user   = optional(string)
    elasticsearch_secret = optional(string)
    elasticsearch_ca_arn = optional(string)
    elasticsearch_port   = optional(number, 9200)
    kafka_tls = optional(object({
      ca_arn          = string
      certificate_arn = string
      key_arn         = string
      port            = optional(number, 9094)
    }))
  }))
  default = {}

  validation {
    condition = alltrue([
      for service, config in var.projection_ecs :
      contains(["search", "analytics", "map"], service) &&
      can(regex("^arn:aws:iam::[0-9]{12}:role/.+$", config.execution_role_arn)) &&
      can(regex("^arn:aws:ssm:[a-z0-9-]+:[0-9]{12}:parameter/.+$", config.database_secret_arn)) &&
      can(regex("^${service}(_[a-z0-9]+)*$", config.database_user)) &&
      length(trimspace(config.kafka_bootstrap)) > 0 &&
      alltrue([for origin in config.cors_origins : can(regex("^https://[a-zA-Z0-9.-]+(:[0-9]+)?$", origin))]) &&
      config.desired_count >= (config.expose ? 1 : 0) && floor(config.desired_count) == config.desired_count &&
      (service != "search" || (
        can(regex("^https://[a-zA-Z0-9.-]+:[0-9]+$", config.elasticsearch_url)) &&
        try(endswith(config.elasticsearch_url, ":${config.elasticsearch_port}"), false) &&
        try(length(trimspace(config.elasticsearch_user)) > 0, false) &&
        can(regex("^arn:aws:ssm:[a-z0-9-]+:[0-9]{12}:parameter/.+$", config.elasticsearch_secret)) &&
        config.elasticsearch_port >= 1 && config.elasticsearch_port <= 65535
      ))
    ])
    error_message = "Projection tasks require a supported service, immutable digest, service secrets and HTTPS origins. Search requires verified Elasticsearch HTTPS."
  }
}

resource "terraform_data" "projection_guard" {
  count = length(var.projection_ecs) == 0 ? 0 : 1

  lifecycle {
    precondition {
      condition     = var.reports_http_api != null && var.postgres_rds != null && var.reports_ecs_intermediary != null
      error_message = "Projection tasks require the existing QA HTTP API, ECS cluster and private RDS."
    }
    precondition {
      condition = alltrue([
        for service, config in var.projection_ecs :
        (config.external_migrations == (service == "search" && try(var.database_bootstrap.search_role_isolation, false))) &&
        (!config.external_migrations || (var.environment == "qa" && config.database_user == "search_runtime" &&
        endswith(config.database_secret_arn, ":parameter/${var.project_name}/qa/search/db-password"))) &&
        (contains(keys(var.ecr_repositories), "${service}-service") || try(contains(keys(var.persistent.ecr_repository_urls), "${service}-service"), false)) &&
        (service != "map" || (var.environment == "qa" && contains(try(var.database_bootstrap.extra_databases, []), "map"))) &&
        startswith(config.database_secret_arn, "arn:aws:ssm:${var.aws_region}:${var.expected_account_id}:parameter/${var.project_name}/${var.environment}/${service}/") &&
        (service != "search" || try(startswith(config.elasticsearch_secret, "arn:aws:ssm:${var.aws_region}:${var.expected_account_id}:parameter/${var.project_name}/${var.environment}/search/"), false)) &&
        (service != "search" || config.elasticsearch_ca_arn == null || try(
          startswith(config.elasticsearch_ca_arn, "arn:aws:ssm:${var.aws_region}:${var.expected_account_id}:parameter/${var.project_name}/${var.environment}/search/"), false
        )) &&
        startswith(config.execution_role_arn, "arn:aws:iam::${var.expected_account_id}:role/")
      ])
      error_message = "Provision each ECR repository and use only same-account, service-scoped SSM and execution role references. Isolated Search requires its runtime login and external migrations. Map is only for QA and needs its database in the bootstrap."
    }
  }
}

module "projection_ecs" {
  for_each = var.projection_ecs
  source   = "../../modules/projection-ecs"

  service     = each.key
  name        = "${var.project_name}-${var.environment}-${each.key}"
  region      = var.aws_region
  cluster_arn = one(module.reports_ecs_intermediary[*].cluster_arn)

  deregistration_delay = local.deregistration_delay
  metrics              = local.observed
  config = merge(each.value, {
    image_digest     = lookup(var.release_images, "${each.key}-service", null)
    consumer_enabled = var.events["${each.key}_consumer"]
  })
  repository_url      = try(local.repository_urls["${each.key}-service"], "")
  vpc_id              = local.network.vpc_id
  subnet_ids          = local.network.public_subnet_ids
  origin_listener_arn = one(module.reports_http_api[*].origin_listener_arn)
  origin_sg_id        = one(module.reports_http_api[*].origin_security_group_id)
  paths               = one(module.reports_http_api[*].projection_paths[each.key])
  issuer              = try(var.reports_http_api.issuer, "")
  rds_host            = one(module.postgres_rds[*].address)
  rds_sg_id           = one(module.postgres_rds[*].security_group_id)
  data_sg_id          = module.security.data_security_group_id
  kafka_port          = var.data_kafka_port
  tags                = var.extra_tags

  depends_on = [terraform_data.account_guard, terraform_data.projection_guard]
}
output "projection_ecs" {
  description = "Independent deployment interfaces for optional QA projections."
  value       = length(var.projection_ecs) == 0 ? null : { for service, module_instance in module.projection_ecs : service => module_instance.deployment }
}
