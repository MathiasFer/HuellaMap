variable "reports_real_pilot" {
  description = "Isolated QA Reports service with disposable loopback PostGIS and SeaweedFS."
  type = object({
    image_digest        = string
    desired_count       = optional(number, 0)
    cpu                 = optional(number, 1024)
    memory              = optional(number, 4096)
    identity_private_ip = optional(string)
    use_rds             = optional(bool, false)
  })
  default = null

  validation {
    condition = var.reports_real_pilot == null ? true : (
      can(regex("^sha256:[a-f0-9]{64}$", var.reports_real_pilot.image_digest)) &&
      contains([0, 1], var.reports_real_pilot.desired_count) && (
        var.reports_real_pilot.identity_private_ip == null ? true : (
          startswith(var.reports_real_pilot.identity_private_ip, "10.10.") &&
          can(cidrhost("${var.reports_real_pilot.identity_private_ip}/32", 0))
        )
      )
    )
    error_message = "Use an immutable Reports digest and at most one task with disposable dependencies."
  }
}

locals {
  reports_pilot_rds            = try(var.reports_real_pilot.use_rds, false)
  reports_pilot_tls            = local.identity_pilot_https && try(var.reports_real_pilot.identity_private_ip != null, false)
  reports_real_pilot_name      = "${var.project_name}-qa-reports-fargate"
  reports_real_pilot_ssm       = "arn:aws:ssm:${var.aws_region}:${var.expected_account_id}:parameter/huellamap/qa/reports-real-pilot"
  reports_real_pilot_db_secret = "${local.reports_real_pilot_ssm}/DB_PASSWORD"
  reports_real_pilot_s3_secret = "${local.reports_real_pilot_ssm}/STORAGE_PASSWORD"
  reports_real_pilot_access_id = "hm36-seaweed-local-only"
  reports_real_pilot_bucket    = "hm36-reports-pilot"
}

resource "aws_cloudwatch_log_group" "reports_real_pilot" {
  count             = var.reports_real_pilot == null ? 0 : 1
  name              = "/ecs/${local.reports_real_pilot_name}"
  retention_in_days = 7

  lifecycle {
    precondition {
      condition = var.environment == "qa" && var.expected_account_id == "485209667102" && (
        var.aws_region == "us-east-1" && var.identity_ecs_pilot != null
      )
      error_message = "The isolated Reports service requires the QA pilot cluster in account 485209667102."
    }
  }
  depends_on = [terraform_data.account_guard]
}

resource "aws_security_group" "reports_real_pilot" {
  count       = length(aws_cloudwatch_log_group.reports_real_pilot)
  name        = local.reports_real_pilot_name
  description = "Isolated Reports pilot; no inbound access"
  vpc_id      = module.networking.vpc_id
}

resource "aws_vpc_security_group_egress_rule" "reports_real_pilot_https" {
  count             = length(aws_security_group.reports_real_pilot)
  security_group_id = aws_security_group.reports_real_pilot[count.index].id
  description       = "HTTPS image pulls, SSM injection and CloudWatch logging"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_ecs_task_definition" "reports_real_pilot" {
  count                    = length(aws_cloudwatch_log_group.reports_real_pilot)
  family                   = local.reports_real_pilot_name
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  execution_role_arn       = "arn:aws:iam::${var.expected_account_id}:role/LabRole"
  cpu                      = var.reports_real_pilot.cpu
  memory                   = var.reports_real_pilot.memory


  dynamic "volume" {
    for_each = local.reports_pilot_rds ? [1] : []
    content {
      name = "rds-ca"
    }
  }

  lifecycle {
    precondition {
      condition     = !local.reports_pilot_rds || var.postgres_rds != null
      error_message = "Enable the private QA RDS target before configuring this pilot for RDS."
    }
  }
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  container_definitions = jsonencode([
    for container in concat([
      {
        name      = "postgres"
        image     = "docker.io/postgis/postgis@sha256:44126d872ac91993766c341e369c539e8196614321765d36a6f1bab0419a5fa5"
        essential = true
        command   = ["postgres", "-c", "listen_addresses=127.0.0.1"]
        environment = [
          { name = "POSTGRES_DB", value = "reports_pilot" },
          { name = "POSTGRES_USER", value = "reports_pilot" }
        ]
        secrets = [{ name = "POSTGRES_PASSWORD", valueFrom = local.reports_real_pilot_db_secret }]
        healthCheck = {
          command  = ["CMD-SHELL", "pg_isready -h 127.0.0.1 -U reports_pilot -d reports_pilot"]
          interval = 10
          timeout  = 5
          retries  = 4
        }
      },
      {
        name        = "seaweedfs"
        image       = "docker.io/chrislusf/seaweedfs@sha256:84429e5f21fad82246f5cfae7b39e9a17da18afb62f2b79c25ccd364ab02793b"
        essential   = true
        command     = ["mini", "-dir=/data", "-ip=127.0.0.1", "-ip.bind=127.0.0.1", "-s3.port=5000"]
        environment = [{ name = "AWS_ACCESS_KEY_ID", value = local.reports_real_pilot_access_id }]
        secrets = [
          { name = "AWS_SECRET_ACCESS_KEY", valueFrom = local.reports_real_pilot_s3_secret },
          { name = "WEED_S3_SSE_KEK", valueFrom = "${local.reports_real_pilot_ssm}/STORAGE_ENCRYPTION_KEY" }
        ]
      },
      {
        name       = "storage-init"
        image      = "docker.io/amazon/aws-cli@sha256:3b018ce74732c98acf6f1de59b3a89587cb7f9eb6ea0d1447d1779091b2bf057"
        essential  = false
        entryPoint = ["/bin/sh", "-ec"]
        command = [<<-EOT
          for attempt in $(seq 1 30); do
            if aws --endpoint-url http://127.0.0.1:5000 --cli-connect-timeout 2 --cli-read-timeout 3 s3api head-bucket --bucket "$PILOT_BUCKET" >/dev/null 2>&1 ||
               aws --endpoint-url http://127.0.0.1:5000 --cli-connect-timeout 2 --cli-read-timeout 3 s3api create-bucket --bucket "$PILOT_BUCKET" >/dev/null 2>&1; then
              echo 'Reports pilot: loopback bucket ready'
              exit 0
            fi
            sleep 2
          done
          exit 1
        EOT
        ]
        dependsOn = [{ containerName = "seaweedfs", condition = "START" }]
        environment = [
          { name = "AWS_ACCESS_KEY_ID", value = local.reports_real_pilot_access_id },
          { name = "AWS_REGION", value = "us-east-1" },
          { name = "AWS_MAX_ATTEMPTS", value = "1" },
          { name = "AWS_EC2_METADATA_DISABLED", value = "true" },
          { name = "PILOT_BUCKET", value = local.reports_real_pilot_bucket }
        ]
        secrets = [{ name = "AWS_SECRET_ACCESS_KEY", valueFrom = local.reports_real_pilot_s3_secret }]
      },
      {
        name       = "reports"
        image      = "${module.ecr.repository_urls["reports-service"]}@${var.reports_real_pilot.image_digest}"
        essential  = true
        dependsOn  = concat(local.reports_pilot_rds ? local.rds_pilot_dependency : local.local_postgres_dependency, [{ containerName = "storage-init", condition = "SUCCESS" }])
        entryPoint = ["/bin/sh", "-ec"]
        command = [<<-EOT
          if [ "$AWS_ACCESS_KEY_ID" != hm36-seaweed-local-only ] ||
             [ -n "${"$"}{AWS_CONTAINER_CREDENTIALS_RELATIVE_URI:-}${"$"}{AWS_CONTAINER_CREDENTIALS_FULL_URI:-}${"$"}{AWS_SESSION_TOKEN:-}${"$"}{AWS_WEB_IDENTITY_TOKEN_FILE:-}" ]; then
            echo 'Unexpected AWS credential source' >&2
            exit 1
          fi
          echo 'Reports pilot: loopback-only storage credentials; no ECS task credential URI'
          if [ -n "$PILOT_TLS_CA" ]; then
            umask 077
            printf '%s\n' "$PILOT_TLS_CA" > /tmp/identity-pilot-ca.pem
            cp "$JAVA_HOME/lib/security/cacerts" /tmp/reports-pilot-cacerts
            keytool -importcert -noprompt -alias identity-pilot -file /tmp/identity-pilot-ca.pem -keystore /tmp/reports-pilot-cacerts -storepass changeit >/dev/null
            unset PILOT_TLS_CA
            export JAVA_TOOL_OPTIONS="$JAVA_TOOL_OPTIONS -Djavax.net.ssl.trustStore=/tmp/reports-pilot-cacerts"
            if [ "$PILOT_CONFIGURE_HOSTS" = "true" ]; then
              printf '%s\n' "$PILOT_IDENTITY_IP ${local.identity_pilot_hostname}" >> /etc/hosts
              chmod 0444 /tmp/reports-pilot-cacerts
              exec su -m -s /bin/sh app -c 'exec java -jar /app/reports-service.jar'
            fi
            printf '%s\n' '127.0.0.1 localhost' "$PILOT_IDENTITY_IP ${local.identity_pilot_hostname}" > /tmp/reports-pilot-hosts
            export JAVA_TOOL_OPTIONS="$JAVA_TOOL_OPTIONS -Djdk.net.hosts.file=/tmp/reports-pilot-hosts"
          fi
          exec java -jar /app/reports-service.jar
        EOT
        ]
        environment = [
          { name = "SERVER_ADDRESS", value = "127.0.0.1" },
          { name = "REPORTS_DB_URL", value = local.reports_pilot_rds ? "${local.rds_pilot_jdbc}/reports_pilot${local.rds_pilot_jdbc_tls}" : "jdbc:postgresql://127.0.0.1:5432/reports_pilot" },
          { name = "REPORTS_DB_USER", value = "reports_pilot" },
          { name = "REPORTS_S3_BUCKET", value = local.reports_real_pilot_bucket },
          { name = "S3_ENDPOINT", value = "http://127.0.0.1:5000" },
          { name = "S3_SIGNING_ENDPOINT", value = "http://127.0.0.1:5000" },
          { name = "AWS_ACCESS_KEY_ID", value = local.reports_real_pilot_access_id },
          { name = "AWS_REGION", value = "us-east-1" },
          { name = "AWS_EC2_METADATA_DISABLED", value = "true" },
          { name = "OIDC_ISSUER_URI", value = local.reports_pilot_tls ? "${local.identity_pilot_issuer_host}/realms/huellamap" : "https://identity-pilot.invalid/auth/realms/huellamap" },
          { name = "HUELLAMAP_EVENTS_ENABLED", value = "false" },
          { name = "GEOCODING_ENABLED", value = "false" },
          { name = "GROQ_ENABLED", value = "false" },
          { name = "N8N_ENABLED", value = "false" },
          { name = "PILOT_IDENTITY_IP", value = coalesce(var.reports_real_pilot.identity_private_ip, "unused") },
          { name = "PILOT_CONFIGURE_HOSTS", value = tostring(local.reports_pilot_rds && local.reports_pilot_tls) }
        ]
        secrets = concat([
          { name = "REPORTS_DB_PASSWORD", valueFrom = local.reports_pilot_rds ? "${local.rds_pilot_secret_arn}/reports/DB_PASSWORD" : local.reports_real_pilot_db_secret },
          { name = "AWS_SECRET_ACCESS_KEY", valueFrom = local.reports_real_pilot_s3_secret }
        ], local.reports_pilot_tls ? [{ name = "PILOT_TLS_CA", valueFrom = "${local.identity_pilot_prefix}/TLS_CA" }] : [])
        healthCheck = {
          command     = ["CMD-SHELL", "wget -q -O /dev/null http://127.0.0.1:8080/actuator/health/readiness && wget -q -O /dev/null http://127.0.0.1:8080/api/reports"]
          interval    = 15
          timeout     = 5
          retries     = 4
          startPeriod = 120
        }
      }
      ], local.reports_pilot_tls ? [
      {
        name       = "reports-e2e"
        image      = "docker.io/library/python@sha256:f78d4aeebc7903c6a445e7480e2d765dc0f67e6d235564e66f1f556172e60612"
        essential  = false
        dependsOn  = [{ containerName = "reports", condition = "HEALTHY" }]
        entryPoint = ["/bin/sh", "-ec"]
        secrets    = [{ name = "PILOT_TLS_CA", valueFrom = "${local.identity_pilot_prefix}/TLS_CA" }]
        command = [<<-EOT
          apk add --no-cache openssl >/dev/null
          mkdir -p /tmp/pilot/tests/identity /tmp/pilot/tests/e2e
          printf '%s' '${filebase64("${path.module}/../../../../tests/identity/test_oidc_integration.py")}' | base64 -d > /tmp/pilot/tests/identity/test_oidc_integration.py
          printf '%s' '${filebase64("${path.module}/../../../../tests/e2e/test_reports_api_e2e.py")}' | base64 -d > /tmp/pilot/tests/e2e/test_reports_api_e2e.py
          printf '%s\n' "$PILOT_TLS_CA" > /tmp/pilot-ca.pem
          unset PILOT_TLS_CA
          export SSL_CERT_FILE=/tmp/pilot-ca.pem
          printf '%s\n' '${coalesce(var.reports_real_pilot.identity_private_ip, "unused")} ${local.identity_pilot_hostname}' >> /etc/hosts
          export IDENTITY_ISSUER='${local.identity_pilot_issuer_host}/realms/huellamap'
          export E2E_API_BASE_URL=http://127.0.0.1:8080
          export IDENTITY_CLIENT_ID=huellamap-desktop
          export IDENTITY_REDIRECT_URI=http://127.0.0.1:49152/oauth/callback
          export E2E_HM36_DISPOSABLE_REALM=true
          python - <<'PY'
          import os, time, urllib.request
          for _ in range(24):
              try:
                  with urllib.request.urlopen(os.environ["IDENTITY_ISSUER"] + "/.well-known/openid-configuration", timeout=3) as r:
                      if r.status == 200:
                          print("PASS: Reports test runner verified private issuer TLS")
                          break
              except OSError:
                  time.sleep(5)
          else:
              raise SystemExit("Private issuer was unavailable over verified TLS")
          PY
          timeout 180 python -u /tmp/pilot/tests/e2e/test_reports_api_e2e.py
        EOT
        ]
      }
      ] : [], local.reports_pilot_rds ? [local.rds_ca_init_container] : []) : merge(container, {
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.reports_real_pilot[count.index].name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "pilot"
        }
      }
    }, local.reports_pilot_rds && container.name == "reports" ? { mountPoints = [local.rds_ca_mount] } : {}, local.reports_pilot_rds && local.reports_pilot_tls && container.name == "reports" ? { user = "0" } : {})
    if container.name != "postgres" || !local.reports_pilot_rds
  ])
}

resource "aws_ecs_service" "reports_real_pilot" {
  count            = length(aws_cloudwatch_log_group.reports_real_pilot)
  name             = "reports-real-pilot"
  cluster          = aws_ecs_cluster.identity_pilot[count.index].arn
  task_definition  = aws_ecs_task_definition.reports_real_pilot[count.index].arn
  desired_count    = var.reports_real_pilot.desired_count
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
    security_groups  = [aws_security_group.reports_real_pilot[count.index].id]
    assign_public_ip = true
  }

  depends_on = [aws_vpc_security_group_egress_rule.reports_real_pilot_https]
}
