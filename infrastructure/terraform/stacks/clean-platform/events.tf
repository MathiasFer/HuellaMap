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
  })
  default  = {}
  nullable = false
}

locals {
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
        alltrue([for service in ["search", "analytics"] : !var.events["${service}_consumer"] || try(var.projection_ecs[service].kafka_tls != null, false)])
      )
      error_message = "Events need the data host and Reports. Consumers need their service with Kafka TLS. The backfill and n8n need the outbox."
    }
  }
}
