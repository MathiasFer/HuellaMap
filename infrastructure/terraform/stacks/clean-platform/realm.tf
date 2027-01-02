# One-off ECS task that applies the versioned realm (infrastructure/realm/reconcile.py). Terraform only defines it.
locals {
  # Its database access and public address are the ones of Identity.
  identity_container = { for item in lookup(local.identity_containers, "live", []) : item.name => item }
}

resource "aws_ecs_task_definition" "realm" {
  for_each                 = local.qa_identity
  family                   = "${local.identity_name}-realm"
  requires_compatibilities = ["FARGATE"]
  execution_role_arn       = each.value.execution_role_arn
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 2048
  tags                     = var.extra_tags

  volume {
    name = "rds-ca"
  }

  container_definitions = jsonencode([
    local.identity_container["rds-ca"],
    {
      name       = "administrator"
      image      = "${local.repository_urls["identity-service"]}@${each.value.digest}"
      essential  = false
      entryPoint = ["/opt/keycloak/bin/kc.sh"]
      # A run that stopped halfway leaves this client, with the same secret. The next container then uses it.
      command     = ["bootstrap-admin", "service", "--optimized", "--no-prompt", "--client-id", "huellamap-realm-bootstrap", "--client-secret:env", "ADMIN_SECRET"]
      dependsOn   = [{ containerName = "rds-ca", condition = "SUCCESS" }]
      mountPoints = [{ sourceVolume = "rds-ca", containerPath = "/run/rds-ca", readOnly = true }]
      environment = local.identity_container["identity"].environment
      secrets = concat(local.identity_container["identity"].secrets, [
        { name = "ADMIN_SECRET", valueFrom = "${local.identity_secret_prefix}identity-service/BOOTSTRAP_ADMIN_PASSWORD" },
      ])
      logConfiguration = local.identity_container["identity"].logConfiguration
    },
    {
      name       = "reconcile"
      image      = "docker.io/library/python@sha256:f78d4aeebc7903c6a445e7480e2d765dc0f67e6d235564e66f1f556172e60612"
      essential  = true
      entryPoint = ["python", "-c"]
      command    = [file("${path.module}/../../../realm/reconcile.py")]
      dependsOn  = [{ containerName = "administrator", condition = "COMPLETE" }]
      environment = [
        { name = "BASE_URL", value = "https://${local.qa_identity_origin}/auth" },
        { name = "ENVIRONMENT", value = var.environment },
        { name = "REALM", value = base64gzip(file("${path.module}/../../../../services/identity-service/realm/huellamap-realm.json")) },
      ]
      secrets = concat(
        [{ name = "ADMIN_SECRET", valueFrom = "${local.identity_secret_prefix}identity-service/BOOTSTRAP_ADMIN_PASSWORD" }],
        contains(keys(var.integration_ecs), "organization") ? [{ name = "ORGANIZATION_CLIENT_SECRET", valueFrom = "${local.identity_secret_prefix}organization/service-client-secret" }] : [],
        local.observed ? [{ name = "METRICS_CLIENT_SECRET", valueFrom = "${local.identity_secret_prefix}observability/client-secret" }] : [],
      )
      logConfiguration = local.identity_container["identity"].logConfiguration
    },
  ])
}

output "realm_task" {
  description = "One-off task that applies the versioned realm. It contains no secrets."
  value = var.identity_ecs == null ? null : {
    account         = var.expected_account_id
    region          = var.aws_region
    cluster         = one(aws_ecs_cluster.identity[*].arn)
    task_definition = aws_ecs_task_definition.realm["live"].arn
    subnets         = local.network.public_subnet_ids
    security_group  = aws_security_group.qa_identity["live"].id
  }
}
