variable "observability" {
  description = "Enable the optional QA-only Session Manager tunnel to Grafana on the existing data host."
  type        = bool
  default     = false
}

locals {
  observed = var.observability && var.environment == "qa" && var.data_host != null
  # Prometheus runs in the data host and reads each task directly. These ports are not in the load balancers nor in the gateway.
  observed_tasks = !local.observed ? {} : merge(
    { for name, group in aws_security_group.qa_identity : "identity" => { group = group.id, port = 9000 } },
    { for module_instance in module.reports_ecs_intermediary : "reports" => { group = module_instance.security_group_id, port = 8080 } },
    { for name, module_instance in module.projection_ecs : name => { group = module_instance.security_group_id, port = 8080 } },
    { for module_instance in module.organization : "organization" => { group = module_instance.security_group_id, port = 8080 } },
    { for module_instance in module.scraper : "scraper" => { group = module_instance.security_group_id, port = 8080 } },
    { for module_instance in module.enrichment : "enrichment" => { group = module_instance.security_group_id, port = 8080 } },
    { for module_instance in module.deduplication : "deduplication" => { group = module_instance.security_group_id, port = 8080 } },
  )
}

resource "aws_vpc_security_group_egress_rule" "observability" {
  for_each                     = local.observed_tasks
  security_group_id            = module.security.data_security_group_id
  referenced_security_group_id = each.value.group
  from_port                    = each.value.port
  to_port                      = each.value.port
  ip_protocol                  = "tcp"
  description                  = "Metrics and readiness of ${each.key}"
  tags                         = var.extra_tags
}

resource "aws_vpc_security_group_ingress_rule" "observability" {
  for_each                     = local.observed_tasks
  security_group_id            = each.value.group
  referenced_security_group_id = module.security.data_security_group_id
  from_port                    = each.value.port
  to_port                      = each.value.port
  ip_protocol                  = "tcp"
  description                  = "Metrics and readiness from the data host"
  tags                         = var.extra_tags
}

resource "terraform_data" "observability_guard" {
  count = var.observability ? 1 : 0

  lifecycle {
    precondition {
      condition     = var.environment == "qa" && var.data_host != null
      error_message = "Observability requires the existing disposable QA data host."
    }
  }
}

resource "aws_ssm_document" "grafana_tunnel" {
  count           = local.observed ? 1 : 0
  name            = "${var.project_name}-qa-grafana"
  document_type   = "Session"
  document_format = "JSON"
  tags            = var.extra_tags
  content = jsonencode({
    schemaVersion = "1.0"
    description   = "Forward only to the existing QA host's loopback Grafana listener."
    sessionType   = "Port"
    inputs        = { idleSessionTimeout = "10", maxSessionDuration = "30" }
    properties = {
      type            = "LocalPortForwarding"
      host            = "127.0.0.1"
      portNumber      = "3000"
      localPortNumber = "13000"
    }
  })

  depends_on = [terraform_data.account_guard, terraform_data.observability_guard]
}

output "grafana_tunnel" {
  description = "Scoped port forwarding. scripts/qa-observability.py installs the Compose project on the QA host."
  value = length(aws_ssm_document.grafana_tunnel) == 0 ? null : {
    document    = aws_ssm_document.grafana_tunnel[0].name
    instance_id = one(module.data_host[*].instance_id)
    local_port  = 13000
  }
}
