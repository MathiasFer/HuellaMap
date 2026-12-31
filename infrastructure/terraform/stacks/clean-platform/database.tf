# One-off ECS task that prepares the application databases (infrastructure/database-bootstrap).
# Terraform only defines it. scripts/run-database-bootstrap.py starts it after an explicit request.
variable "database_bootstrap" {
  description = "Database bootstrap task. The execution role must read the RDS administrator secret and the application secrets."
  type = object({
    execution_role_arn    = string
    rds_ca_sha256         = string
    search_role_isolation = optional(bool, false)
    # Databases of the services of HM-68, on the same RDS instance. Each one has its own owner and password.
    extra_databases = optional(set(string), [])
  })
  default = null
  validation {
    condition = var.database_bootstrap == null ? true : (
      can(regex("^arn:aws:iam::[0-9]{12}:role/.+$", var.database_bootstrap.execution_role_arn)) &&
      can(regex("^[a-f0-9]{64}$", var.database_bootstrap.rds_ca_sha256)) &&
      length(setsubtract(var.database_bootstrap.extra_databases, ["map", "organizations", "scraper"])) == 0
    )
    error_message = "Set an execution role ARN, the SHA-256 of the regional RDS CA bundle and only known databases."
  }
}

locals {
  database_bootstrap      = var.database_bootstrap == null ? {} : { task = var.database_bootstrap }
  database_bootstrap_name = "${var.project_name}-${var.environment}-database-bootstrap"
  # Same names as scripts/bootstrap-secrets.py.
  database_password_parameters = {
    PASSWORD_KEYCLOAK            = "identity-service/DB_PASSWORD"
    PASSWORD_REPORTS             = "reports-service/ecs/REPORTS_DB_PASSWORD"
    PASSWORD_SEARCH              = "search/db-password"
    PASSWORD_ANALYTICS           = "analytics/db-password"
    PASSWORD_N8N                 = "automation/N8N_DB_PASSWORD"
    PASSWORD_AUTOMATION_WORKFLOW = "automation/N8N_AUTOMATION_DB_PASSWORD"
  }
  extra_database_parameters = {
    map           = "map/db-password"
    organizations = "organization/db-password"
    scraper       = "scraper/db-password"
  }
}

resource "aws_security_group" "database_bootstrap" {
  for_each    = local.database_bootstrap
  name        = local.database_bootstrap_name
  description = "Database bootstrap task. No inbound access."
  vpc_id      = local.network.vpc_id
  tags        = var.extra_tags

  lifecycle {
    precondition {
      condition     = var.postgres_rds != null && startswith(each.value.execution_role_arn, "arn:aws:iam::${var.expected_account_id}:role/") && (!each.value.search_role_isolation || var.environment == "qa")
      error_message = "The database bootstrap requires RDS and a same-account execution role. Search role isolation is QA-only."
    }
  }
}

resource "aws_vpc_security_group_egress_rule" "database_bootstrap_https" {
  for_each          = local.database_bootstrap
  security_group_id = aws_security_group.database_bootstrap[each.key].id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_ecs_cluster" "bootstrap" {
  for_each = local.database_bootstrap
  name     = "${var.project_name}-${var.environment}-bootstrap"
  tags     = var.extra_tags

  depends_on = [terraform_data.account_guard]
}

resource "aws_cloudwatch_log_group" "database_bootstrap" {
  for_each          = local.database_bootstrap
  name              = "/ecs/${local.database_bootstrap_name}"
  retention_in_days = 7
  tags              = var.extra_tags
}

locals {
  # Also used by database-backup.tf, for the same reason as identity_containers.
  database_containers = { for key, value in local.database_bootstrap : key => [
    {
      name       = "fetch"
      image      = "docker.io/library/python@sha256:f78d4aeebc7903c6a445e7480e2d765dc0f67e6d235564e66f1f556172e60612"
      essential  = false
      entryPoint = ["python", "-c"]
      command    = [file("${path.module}/../../../database-bootstrap/fetch.py")]
      environment = [
        { name = "RDS_CA_URL", value = "https://truststore.pki.rds.amazonaws.com/${var.aws_region}/${var.aws_region}-bundle.pem" },
        { name = "RDS_CA_SHA256", value = value.rds_ca_sha256 },
      ]
      mountPoints = [{ sourceVolume = "work", containerPath = "/work", readOnly = false }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.database_bootstrap[key].name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "fetch"
        }
      }
    },
    {
      name       = "bootstrap"
      image      = "docker.io/postgis/postgis@sha256:44126d872ac91993766c341e369c539e8196614321765d36a6f1bab0419a5fa5"
      essential  = true
      entryPoint = ["bash", "-c"]
      command    = [file("${path.module}/../../../database-bootstrap/bootstrap.sh")]
      dependsOn  = [{ containerName = "fetch", condition = "SUCCESS" }]
      environment = concat([
        { name = "PGHOST", value = one(module.postgres_rds[*].address) },
        { name = "PGSSLMODE", value = "verify-full" },
        { name = "PGSSLROOTCERT", value = "/work/rds.pem" },
        { name = "PGCONNECT_TIMEOUT", value = "10" },
        { name = "AUTOMATION_SCHEMA", value = base64gzip(file("${path.module}/../../../../automation/n8n/db/automation-schema.sql")) },
        ], value.search_role_isolation ? [{ name = "SEARCH_ROLE_ISOLATION", value = "1" }] : [],
      length(value.extra_databases) == 0 ? [] : [{ name = "EXTRA_DATABASES", value = join(" ", sort(tolist(value.extra_databases))) }])
      secrets = concat(
        [
          { name = "PGUSER", valueFrom = "${one(module.postgres_rds[*].admin_secret_arn)}:username::" },
          { name = "PGPASSWORD", valueFrom = "${one(module.postgres_rds[*].admin_secret_arn)}:password::" },
        ],
        [for name, parameter in merge(local.database_password_parameters, value.search_role_isolation ? {
          PASSWORD_SEARCH_RUNTIME  = "search/db-password"
          PASSWORD_SEARCH_MIGRATOR = "search/migrator-password"
          } : {}, {
          for name in value.extra_databases : "PASSWORD_${upper(name)}" => local.extra_database_parameters[name]
          }) : {
          name      = name
          valueFrom = "arn:aws:ssm:${var.aws_region}:${var.expected_account_id}:parameter/${var.project_name}/${var.environment}/${parameter}"
        } if name != "PASSWORD_SEARCH" || !value.search_role_isolation]
      )
      mountPoints = [{ sourceVolume = "work", containerPath = "/work", readOnly = false }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.database_bootstrap[key].name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "bootstrap"
        }
      }
    }
  ] }
}

resource "aws_ecs_task_definition" "database_bootstrap" {
  for_each                 = local.database_bootstrap
  family                   = local.database_bootstrap_name
  requires_compatibilities = ["FARGATE"]
  execution_role_arn       = each.value.execution_role_arn
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  tags                     = var.extra_tags

  volume {
    name = "work"
  }

  container_definitions = jsonencode(local.database_containers[each.key])
}

output "database_bootstrap" {
  description = "Input of scripts/run-database-bootstrap.py. It contains no secrets."
  value = var.database_bootstrap == null ? null : {
    account         = var.expected_account_id
    region          = var.aws_region
    cluster         = aws_ecs_cluster.bootstrap["task"].arn
    task_definition = aws_ecs_task_definition.database_bootstrap["task"].arn
    backup_task     = aws_ecs_task_definition.database_backup["task"].arn
    subnets         = local.network.public_subnet_ids
    security_group  = aws_security_group.database_bootstrap["task"].id
    transfer_bucket = one(aws_s3_bucket_policy.database_restore[*].bucket)
  }
}
