variable "identity_ecs_pilot" {
  description = "QA-only isolated Keycloak and disposable PostgreSQL Fargate pilot. Null leaves the pilot absent."
  type = object({
    identity_digest = string
    postgres_digest = string
    desired_count   = optional(number, 0)
    private_https   = optional(bool, false)
    use_rds         = optional(bool, false)
  })
  default = null

  validation {
    condition = var.identity_ecs_pilot == null ? true : (
      can(regex("^sha256:[a-f0-9]{64}$", var.identity_ecs_pilot.identity_digest)) &&
      can(regex("^sha256:[a-f0-9]{64}$", var.identity_ecs_pilot.postgres_digest)) &&
      contains([0, 1], var.identity_ecs_pilot.desired_count)
    )
    error_message = "Use immutable SHA-256 digests and at most one isolated Identity task."
  }
}

locals {
  identity_pilot_rds         = try(var.identity_ecs_pilot.use_rds, false)
  identity_pilot_name        = "${var.project_name}-qa-identity-fargate"
  identity_pilot_prefix      = "arn:aws:ssm:${var.aws_region}:${var.expected_account_id}:parameter/huellamap/qa/identity-ecs-pilot"
  identity_pilot_https       = try(var.identity_ecs_pilot.private_https, false)
  identity_pilot_hostname    = "identity.fargate-pilot.huellamap.internal"
  identity_pilot_issuer_host = local.identity_pilot_https ? "https://${local.identity_pilot_hostname}:8443/auth" : "http://127.0.0.1:8080/auth"

  # HM-46: the parked pilot runs the OIDC probe registered in task definition revision 4
  # (tests/identity/test_oidc_integration.py at 7222d45). Embedding the live test file coupled
  # this task definition to unrelated test edits and forced a replacement on every change.
  # Changing the probe is a deliberate new pilot revision: update the file and the hash together.
  identity_pilot_probe_path   = "${path.module}/files/identity-pilot-oidc-probe.py"
  identity_pilot_probe_sha256 = "01e802713dd5e8c44a5becebec6e9a694228799f0e97483d13ab42afc3241287"
}

resource "aws_ecs_cluster" "identity_pilot" {
  count = var.identity_ecs_pilot == null ? 0 : 1
  name  = local.identity_pilot_name

  lifecycle {
    precondition {
      condition     = var.environment == "qa" && var.expected_account_id == "485209667102" && var.aws_region == "us-east-1"
      error_message = "This pilot is limited to the HuellaMap AWS Academy QA account in us-east-1."
    }
  }
  depends_on = [terraform_data.account_guard]
}

resource "aws_cloudwatch_log_group" "identity_pilot" {
  count             = length(aws_ecs_cluster.identity_pilot)
  name              = "/ecs/${local.identity_pilot_name}"
  retention_in_days = 7
}

resource "aws_security_group" "identity_pilot" {
  count       = length(aws_ecs_cluster.identity_pilot)
  name        = local.identity_pilot_name
  description = "Isolated Identity pilot; no inbound access"
  vpc_id      = module.networking.vpc_id
}

resource "aws_vpc_security_group_egress_rule" "identity_pilot_https" {
  count             = length(aws_ecs_cluster.identity_pilot)
  security_group_id = aws_security_group.identity_pilot[count.index].id
  description       = "HTTPS image pulls, SSM injection and CloudWatch logging"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_ecs_task_definition" "identity_pilot" {
  count                    = length(aws_ecs_cluster.identity_pilot)
  family                   = local.identity_pilot_name
  execution_role_arn       = "arn:aws:iam::${var.expected_account_id}:role/LabRole"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 3072


  dynamic "volume" {
    for_each = local.identity_pilot_rds ? [1] : []
    content {
      name = "rds-ca"
    }
  }

  lifecycle {
    precondition {
      condition     = !local.identity_pilot_rds || var.postgres_rds != null
      error_message = "Enable the private QA RDS target before configuring this pilot for RDS."
    }
    precondition {
      condition     = filesha256(local.identity_pilot_probe_path) == local.identity_pilot_probe_sha256
      error_message = "The pinned Identity pilot OIDC probe changed. Review it as a new pilot revision and update identity_pilot_probe_sha256."
    }
  }
  runtime_platform {
    cpu_architecture        = "X86_64"
    operating_system_family = "LINUX"
  }

  container_definitions = jsonencode([
    for container in concat([
      {
        name      = "postgres"
        image     = "docker.io/library/postgres@${var.identity_ecs_pilot.postgres_digest}"
        command   = ["postgres", "-c", "listen_addresses=127.0.0.1"]
        essential = true
        environment = [
          { name = "POSTGRES_DB", value = "identity_pilot" },
          { name = "POSTGRES_USER", value = "identity_pilot" }
        ]
        secrets = [{ name = "POSTGRES_PASSWORD", valueFrom = "${local.identity_pilot_prefix}/DB_PASSWORD" }]
        healthCheck = {
          command  = ["CMD-SHELL", "pg_isready -h 127.0.0.1 -U identity_pilot -d identity_pilot"]
          interval = 10
          timeout  = 5
          retries  = 3
        }
      },
      {
        name       = "identity"
        image      = "${module.ecr.repository_urls["identity-service"]}@${var.identity_ecs_pilot.identity_digest}"
        essential  = true
        dependsOn  = local.identity_pilot_rds ? local.rds_pilot_dependency : local.local_postgres_dependency
        entryPoint = ["/bin/bash", "-ec"]
        command = [<<-EOT
          for name in AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_CONTAINER_CREDENTIALS_RELATIVE_URI AWS_CONTAINER_CREDENTIALS_FULL_URI AWS_WEB_IDENTITY_TOKEN_FILE AWS_SHARED_CREDENTIALS_FILE; do
            if [[ -v "$name" ]]; then echo "Unexpected AWS credential source: $name" >&2; exit 1; fi
          done
          echo 'Identity pilot: no AWS credential variables or task credential URI'
          if [[ -v PILOT_TLS_CERTIFICATE ]]; then
            umask 077
            printf '%s\n' "$PILOT_TLS_CERTIFICATE" > /tmp/identity-pilot.crt
            printf '%s\n' "$PILOT_TLS_KEY" > /tmp/identity-pilot.key
            unset PILOT_TLS_CERTIFICATE PILOT_TLS_KEY
            export KC_HTTPS_CERTIFICATE_FILE=/tmp/identity-pilot.crt
            export KC_HTTPS_CERTIFICATE_KEY_FILE=/tmp/identity-pilot.key
          fi
          exec /opt/keycloak/bin/kc.sh start --verbose --optimized --import-realm
        EOT
        ]
        environment = [
          { name = "KC_DB_URL", value = local.identity_pilot_rds ? "${local.rds_pilot_jdbc}/keycloak_pilot${local.rds_pilot_jdbc_tls}" : "jdbc:postgresql://127.0.0.1:5432/identity_pilot" },
          { name = "KC_DB_USERNAME", value = local.identity_pilot_rds ? "keycloak_pilot" : "identity_pilot" },
          { name = "KC_HOSTNAME", value = local.identity_pilot_issuer_host },
          { name = "KC_HTTP_HOST", value = local.identity_pilot_https ? "0.0.0.0" : "127.0.0.1" },
          { name = "KC_HTTP_MANAGEMENT_HOST", value = "127.0.0.1" },
          { name = "KC_HTTP_MANAGEMENT_SCHEME", value = "http" },
          { name = "KC_BOOTSTRAP_ADMIN_USERNAME", value = "pilot-admin" },
          { name = "KC_CACHE", value = "local" },
          { name = "AWS_EC2_METADATA_DISABLED", value = "true" }
        ]
        secrets = concat([
          { name = "KC_DB_PASSWORD", valueFrom = local.identity_pilot_rds ? "${local.rds_pilot_secret_arn}/keycloak/DB_PASSWORD" : "${local.identity_pilot_prefix}/DB_PASSWORD" },
          { name = "KC_BOOTSTRAP_ADMIN_PASSWORD", valueFrom = "${local.identity_pilot_prefix}/ADMIN_PASSWORD" }
          ], local.identity_pilot_https ? [
          { name = "PILOT_TLS_CERTIFICATE", valueFrom = "${local.identity_pilot_prefix}/TLS_CERTIFICATE" },
          { name = "PILOT_TLS_KEY", valueFrom = "${local.identity_pilot_prefix}/TLS_KEY" }
        ] : [])
        healthCheck = {
          command     = ["CMD", "/bin/bash", "-ec", "exec 3<>/dev/tcp/127.0.0.1/9000; printf 'GET /auth/health/ready HTTP/1.1\\r\\nHost: localhost\\r\\nConnection: close\\r\\n\\r\\n' >&3; read -r status <&3; [[ \"$status\" == 'HTTP/1.1 200 '* ]]"]
          interval    = 15
          timeout     = 5
          retries     = 4
          startPeriod = 120
        }
      }
      ,
      {
        name       = "oidc-probe"
        image      = "docker.io/library/python@sha256:f78d4aeebc7903c6a445e7480e2d765dc0f67e6d235564e66f1f556172e60612"
        essential  = false
        dependsOn  = [{ containerName = "identity", condition = "HEALTHY" }]
        secrets    = local.identity_pilot_https ? [{ name = "PILOT_TLS_CA", valueFrom = "${local.identity_pilot_prefix}/TLS_CA" }] : []
        entryPoint = ["/bin/sh", "-ec"]
        command = [<<-EOT
          apk add --no-cache openssl >/dev/null
          printf '%s' '${filebase64(local.identity_pilot_probe_path)}' | base64 -d > /tmp/oidc-test.py
          export IDENTITY_TEST_USERNAME="hm36-$(python -c 'import secrets; print(secrets.token_hex(6))')"
          export IDENTITY_TEST_PASSWORD="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
          if [ -n "$PILOT_TLS_CA" ]; then
            printf '%s\n' "$PILOT_TLS_CA" > /tmp/identity-pilot-ca.pem
            export SSL_CERT_FILE=/tmp/identity-pilot-ca.pem
            printf '%s\n' '127.0.0.1 ${local.identity_pilot_hostname}' >> /etc/hosts
          fi
          export IDENTITY_ISSUER='${local.identity_pilot_issuer_host}/realms/huellamap'
          export IDENTITY_FORWARD_HEADERS=false
          timeout 120 python -u /tmp/oidc-test.py --mode register --state-file /tmp/oidc-state.json
          timeout 120 python -u /tmp/oidc-test.py --mode persisted --state-file /tmp/oidc-state.json
        EOT
        ]
      }
      ], local.identity_pilot_rds ? [local.rds_ca_init_container] : []) : merge(container, {
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.identity_pilot[count.index].name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "pilot"
        }
      }
    }, local.identity_pilot_rds && container.name == "identity" ? { mountPoints = [local.rds_ca_mount] } : {})
    if container.name != "postgres" || !local.identity_pilot_rds
  ])
}

resource "aws_ecs_service" "identity_pilot" {
  count            = length(aws_ecs_cluster.identity_pilot)
  name             = "identity"
  cluster          = aws_ecs_cluster.identity_pilot[count.index].arn
  task_definition  = aws_ecs_task_definition.identity_pilot[count.index].arn
  desired_count    = var.identity_ecs_pilot.desired_count
  launch_type      = "FARGATE"
  platform_version = "1.4.0"

  deployment_minimum_healthy_percent = 0
  deployment_maximum_percent         = 100

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = module.networking.public_subnet_ids
    security_groups  = [aws_security_group.identity_pilot[count.index].id]
    assign_public_ip = true
  }

  depends_on = [aws_vpc_security_group_egress_rule.identity_pilot_https]
}
