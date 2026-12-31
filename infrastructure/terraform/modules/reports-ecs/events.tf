# Event features of Reports. The outbox, the backfill and the n8n delivery are separate switches.
locals {
  events        = local.intermediary ? var.config.events : null
  events_n8n    = try(local.events.n8n_webhook_url, null) != null
  events_ssm    = "arn:aws:ssm:${var.region}:${var.account_id}:parameter/${var.project_name}/${var.environment}"
  events_launch = local.events_n8n ? replace(file("${path.module}/launch-events.sh"), "\r\n", "\n") : ""
  external      = local.intermediary ? var.config.external : null
  external_environment = local.external == null ? {} : {
    EXTERNAL_INGESTION_ENABLED    = "true"
    EXTERNAL_AUTO_PUBLISH_ALLOWED = "false"
    EXTERNAL_QUEUE                = "${local.external.namespace}.reports.work"
    EXTERNAL_RETRY_ROUTE          = "${local.external.namespace}.delay:reports.retry"
    EXTERNAL_DEAD_LETTER_ROUTE    = "${local.external.namespace}.dead:reports"
    SPRING_RABBITMQ_SSL_BUNDLE    = "broker"
  }
  external_secrets = local.external == null ? {} : {
    RABBITMQ_URL                                        = "${local.events_ssm}/rabbitmq/reports/url"
    SPRING_SSL_BUNDLE_PEM_BROKER_TRUSTSTORE_CERTIFICATE = "${local.events_ssm}/kafka/ca-pem"
  }
  events_environment = local.events == null ? {} : merge({
    KAFKA_BOOTSTRAP_SERVERS           = local.events.kafka_bootstrap
    HUELLAMAP_EVENTS_OUTBOX_ENABLED   = tostring(local.events.outbox)
    HUELLAMAP_EVENTS_BACKFILL_ENABLED = tostring(local.events.backfill)
    SPRING_KAFKA_SECURITY_PROTOCOL    = "SSL"
    SPRING_KAFKA_SSL_TRUST_STORE_TYPE = "PEM"
    SPRING_KAFKA_SSL_KEY_STORE_TYPE   = "PEM"
    }, local.events_n8n ? {
    HUELLAMAP_EVENTS_CONSUMER_ENABLED = "true"
    HUELLAMAP_EVENTS_N8N_ENABLED      = "true"
    N8N_WEBHOOK_URL                   = local.events.n8n_webhook_url
  } : {})
  events_secrets = local.events == null ? {} : merge({
    SPRING_KAFKA_SSL_TRUST_STORE_CERTIFICATES    = "${local.events_ssm}/kafka/ca-pem"
    SPRING_KAFKA_SSL_KEY_STORE_CERTIFICATE_CHAIN = "${local.events_ssm}/kafka/reports/certificate-pem"
    SPRING_KAFKA_SSL_KEY_STORE_KEY               = "${local.events_ssm}/kafka/reports/key-pem"
    }, local.events_n8n ? {
    N8N_WEBHOOK_SECRET = "${local.events_ssm}/automation/N8N_WEBHOOK_SECRET"
    N8N_WEBHOOK_CA     = "${local.events_ssm}/automation/N8N_WEBHOOK_CA_PEM"
  } : {})
}

resource "terraform_data" "events_guard" {
  count = local.events == null ? 0 : 1

  lifecycle {
    precondition {
      condition = (
        can(regex("^[0-9.]+:9094$", local.events.kafka_bootstrap)) &&
        (local.events.outbox || (!local.events.backfill && !local.events_n8n)) &&
        (!local.events_n8n || can(regex("^https://[0-9.]+:8443/webhook/huellamap-report$", local.events.n8n_webhook_url)))
      )
      error_message = "Events use the TLS ports of the data host. The backfill and n8n need the outbox."
    }
  }
}

# The task reaches only the ports of the features that are on.
resource "aws_vpc_security_group_egress_rule" "events" {
  for_each = merge(
    local.events == null ? {} : { kafka = 9094 },
    local.events_n8n ? { n8n = 8443 } : {},
    local.external == null ? {} : { rabbitmq = 5671 },
  )

  security_group_id            = aws_security_group.task.id
  referenced_security_group_id = var.data_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = each.value
  to_port                      = each.value
  depends_on                   = [terraform_data.events_guard]
}

resource "aws_vpc_security_group_ingress_rule" "events" {
  for_each = aws_vpc_security_group_egress_rule.events

  security_group_id            = var.data_security_group_id
  referenced_security_group_id = aws_security_group.task.id
  ip_protocol                  = "tcp"
  from_port                    = each.value.from_port
  to_port                      = each.value.to_port
}
