locals {
  intermediary_launch = replace(file("${path.module}/launch-intermediary.sh"), "\r\n", "\n")
  identity_path       = "/run/reports-storage/client.p12"
  identity_mount = [{
    sourceVolume  = "storage-identity"
    containerPath = "/run/reports-storage"
    readOnly      = false
  }]
  broker_log = {
    logDriver = "awslogs"
    options = {
      awslogs-group         = aws_cloudwatch_log_group.this.name
      awslogs-region        = var.region
      awslogs-stream-prefix = "certificates"
    }
  }
  broker_origin = try(var.config.intermediary.origin, "")
  renewer_image = try(var.config.intermediary.renewer_image, "")
  broker_application = {
    user        = "10001:10001"
    mountPoints = local.identity_mount
    dependsOn   = [{ containerName = "identity-volume-init", condition = "SUCCESS" }]
    entryPoint  = ["/bin/sh", "-ec"]
    command     = [local.events_launch == "" ? local.intermediary_launch : "${local.events_launch}${local.intermediary_launch}"]
    environment = [for name, value in merge(var.config.environment, {
      AWS_EC2_METADATA_DISABLED       = "true"
      HUELLAMAP_STORAGE_PROVIDER      = "broker"
      HUELLAMAP_EVENTS_ENABLED        = "false"
      SPRING_FLYWAY_ENABLED           = "false"
      REPORTS_STORAGE_BROKER_ORIGIN   = local.broker_origin
      REPORTS_STORAGE_BROKER_IDENTITY = local.identity_path
      REPORTS_STORAGE_BROKER_TRUST    = "/tmp/reports-broker-trust.p12"
      REPORTS_RDS_CA_SHA256           = try(var.config.intermediary.rds_ca_sha256, "")
    }, local.events_environment, local.external_environment, var.metrics ? { OBS_PROMETHEUS_ENABLED = "true", MANAGEMENT_ENDPOINTS_WEB_EXPOSURE_INCLUDE = "health,info,prometheus" } : {}) : { name = name, value = value }]
    secrets = [for name, arn in merge(var.config.secrets, local.events_secrets, local.external_secrets) : { name = name, valueFrom = arn } if name != "BROKER_RENEWAL_CA"]
  }
  broker_sidecars = [
    {
      name             = "identity-volume-init"
      image            = local.renewer_image
      essential        = false
      user             = "0"
      entryPoint       = ["/bin/sh", "-ec"]
      command          = ["chown 10001:10001 /run/reports-storage; chmod 0700 /run/reports-storage"]
      mountPoints      = local.identity_mount
      logConfiguration = local.broker_log
    },
    {
      name             = "identity-renewer"
      image            = local.renewer_image
      essential        = true
      user             = "10001:10001"
      mountPoints      = local.identity_mount
      dependsOn        = [{ containerName = "identity-volume-init", condition = "SUCCESS" }]
      logConfiguration = local.broker_log
      entryPoint       = ["/bin/sh", "-ec"]
      command          = [replace(file("${path.module}/launch-renewer.sh"), "\r\n", "\n")]
      environment = [for name, value in {
        AWS_EC2_METADATA_DISABLED       = "true"
        REPORTS_STORAGE_BROKER_ORIGIN   = local.broker_origin
        REPORTS_STORAGE_BROKER_IDENTITY = local.identity_path
        REPORTS_RENEWAL_SERVER_CA       = "/tmp/broker-server-ca.pem"
        REPORTS_RENEWAL_ISSUER_CA       = "/tmp/broker-renewal-ca.pem"
      } : { name = name, value = value }]
      secrets = [for name in ["BROKER_STORE_PASSWORD", "BROKER_SERVER_CA", "BROKER_RENEWAL_CA"] :
        { name = name, valueFrom = lookup(var.config.secrets, name, "") }
      ]
    }
  ]
}

resource "aws_vpc_security_group_egress_rule" "intermediary" {
  for_each = local.intermediary ? { broker = 8443, rds = 5432 } : {}

  security_group_id            = aws_security_group.task.id
  referenced_security_group_id = each.key == "broker" ? try(var.config.intermediary.security_group_id, null) : try(var.config.intermediary.rds_security_group_id, null)
  ip_protocol                  = "tcp"
  from_port                    = each.value
  to_port                      = each.value
  depends_on                   = [terraform_data.guard]
}

resource "aws_vpc_security_group_ingress_rule" "intermediary" {
  for_each = aws_vpc_security_group_egress_rule.intermediary

  security_group_id            = each.value.referenced_security_group_id
  referenced_security_group_id = aws_security_group.task.id
  ip_protocol                  = "tcp"
  from_port                    = each.value.from_port
  to_port                      = each.value.to_port
}
