# One-off ECS task that dumps the databases that cannot be rebuilt: keycloak, reports and n8n. Terraform only
# defines it; scripts/clean_account.py backup starts it, encrypts the dumps outside AWS and deletes the copies.
locals {
  database_task = try(jsondecode(aws_ecs_task_definition.database_bootstrap["task"].container_definitions), [])
}

resource "aws_ecs_task_definition" "database_backup" {
  for_each                 = local.database_bootstrap
  family                   = "${local.database_bootstrap_name}-backup"
  requires_compatibilities = ["FARGATE"]
  execution_role_arn       = each.value.execution_role_arn
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  tags                     = var.extra_tags

  volume {
    name = "work"
  }

  container_definitions = jsonencode([
    local.database_task[0],
    merge(local.database_task[1], {
      name        = "dump"
      essential   = false
      command     = ["set -euo pipefail; for db in keycloak reports n8n; do pg_dump -Fc -f /work/$db.dump $db; chmod 644 /work/$db.dump; done"]
      environment = [for item in local.database_task[1].environment : item if item.name != "AUTOMATION_SCHEMA"]
      secrets     = [for item in local.database_task[1].secrets : item if contains(["PGUSER", "PGPASSWORD"], item.name)]
    }),
    merge(local.database_task[0], {
      name        = "upload"
      essential   = true
      command     = [file("${path.module}/../../../database-bootstrap/upload.py")]
      environment = []
      dependsOn   = [{ containerName = "dump", condition = "SUCCESS" }]
    }),
  ])
}
