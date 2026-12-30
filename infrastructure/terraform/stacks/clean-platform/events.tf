# Every event feature is off until it is switched on here. Recommended order, checking each step before the next:
# consumers, outbox, backfill (only while it runs) and n8n. Turning a switch off stops that feature and keeps
# its pending work: the outbox stays in PostgreSQL and the consumers continue from their last position.
variable "events" {
  description = "Explicit activation of the event features."
  type = object({
    search_consumer    = optional(bool, false)
    analytics_consumer = optional(bool, false)
    outbox             = optional(bool, false)
    backfill           = optional(bool, false)
    n8n                = optional(bool, false)
    # HM-68: Map reads the reports, Reports receives external posts, and Organization publishes in bulk.
    map_consumer         = optional(bool, false)
    external_reports     = optional(bool, false)
    organization_batches = optional(bool, false)
  })
  default  = {}
  nullable = false
}

locals {
  # Automatic publication of external posts stays off: there is no switch for it here.
  reports_external = !var.events.external_reports ? null : {
    namespace = var.environment
  }
  reports_events = !(var.events.outbox || var.events.backfill || var.events.n8n) ? null : {
    kafka_bootstrap = "${try(var.data_host.private_ip, "")}:9094"
    outbox          = var.events.outbox
    backfill        = var.events.backfill
    n8n_webhook_url = var.events.n8n ? "https://${try(var.data_host.private_ip, "")}:8443/webhook/huellamap-report" : null
  }
}

resource "terraform_data" "events_guard" {
  lifecycle {
    precondition {
      condition = !anytrue(values(var.events)) || (
        var.data_host != null && var.reports_ecs_intermediary != null &&
        (var.events.outbox || !(var.events.backfill || var.events.n8n)) &&
        alltrue([for service in ["search", "analytics", "map"] : !var.events["${service}_consumer"] || try(var.projection_ecs[service].kafka_tls != null, false)])
      )
      error_message = "Events need the data host and Reports. Consumers need their service with Kafka TLS. The backfill and n8n need the outbox."
    }
    precondition {
      condition = (
        (!var.events.external_reports || try(var.data_host.messaging_role_arn != null, false)) &&
        (!var.events.organization_batches || contains(keys(var.integration_ecs), "organization"))
      )
      error_message = "External posts need the RabbitMQ of the data host. The batches need Organization."
    }
  }
}
