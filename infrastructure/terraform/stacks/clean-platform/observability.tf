variable "observability" {
  description = "Enable the optional QA-only Session Manager tunnel to Grafana on the existing data host."
  type        = bool
  default     = false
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
  count           = var.observability && var.environment == "qa" && var.data_host != null ? 1 : 0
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
  description = "Scoped port forwarding. Install the reviewed Compose bundle separately on the QA host."
  value = length(aws_ssm_document.grafana_tunnel) == 0 ? null : {
    document    = aws_ssm_document.grafana_tunnel[0].name
    instance_id = one(module.data_host[*].instance_id)
    local_port  = 13000
  }
}
