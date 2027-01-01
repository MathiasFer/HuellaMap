variable "identity_ecs" {
  description = "Identity Fargate configuration with private RDS and a canonical HTTPS hostname."
  type = object({
    rds_ca_sha256         = string
    desired_count         = optional(number, 0)
    forward_auth          = optional(bool, false)
    hostname              = optional(string)
    execution_role_arn    = optional(string)
    database_password_arn = optional(string)
  })
  default = null
  validation {
    condition = var.identity_ecs == null ? true : (
      can(regex("^[a-f0-9]{64}$", var.identity_ecs.rds_ca_sha256)) &&
      contains([0, 1, 2], var.identity_ecs.desired_count) &&
      (!var.identity_ecs.forward_auth || var.identity_ecs.desired_count > 0)
    )
    error_message = "Pin the digest and RDS CA; enable forwarding only with at least one task."
  }
}

locals {
  qa_identity = var.identity_ecs == null ? {} : { live = merge(var.identity_ecs, {
    digest = lookup(var.release_images, "identity-service", null)
  }) }
  # A teardown of QA waits until the load balancers drain every task: 5 minutes by default. PROD keeps that value.
  deregistration_delay   = var.environment == "qa" ? 30 : 300
  qa_identity_origin     = try(var.identity_ecs.hostname, null)
  identity_name          = "${var.project_name}-${var.environment}-identity"
  identity_secret_prefix = "arn:aws:ssm:${var.aws_region}:${var.expected_account_id}:parameter/${var.project_name}/${var.environment}/"
}

resource "aws_security_group" "qa_identity" {
  for_each = local.qa_identity
  name     = "${local.identity_name}-ecs"
  vpc_id   = local.network.vpc_id
  lifecycle {
    precondition {
      condition = var.postgres_rds != null && try(
        can(regex("^[a-zA-Z0-9.-]+\\.[a-zA-Z]{2,}$", each.value.hostname)) &&
        startswith(each.value.execution_role_arn, "arn:aws:iam::${var.expected_account_id}:role/") &&
        startswith(each.value.database_password_arn, "${local.identity_secret_prefix}identity-service/"),
        false
      )
      error_message = "Identity requires RDS, a public HTTPS hostname, and same-account execution and database secret references."
    }
  }
}

resource "aws_vpc_security_group_ingress_rule" "qa_identity_alb" {
  for_each                     = local.qa_identity
  security_group_id            = aws_security_group.qa_identity[each.key].id
  referenced_security_group_id = module.security.alb_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_vpc_security_group_egress_rule" "qa_identity_alb" {
  for_each                     = local.qa_identity
  security_group_id            = module.security.alb_security_group_id
  referenced_security_group_id = aws_security_group.qa_identity[each.key].id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_vpc_security_group_egress_rule" "qa_identity_https" {
  for_each          = local.qa_identity
  security_group_id = aws_security_group.qa_identity[each.key].id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_ingress_rule" "qa_identity_cluster" {
  for_each                     = { for pair in setproduct(keys(local.qa_identity), [7800, 57800]) : tostring(pair[1]) => pair[1] }
  security_group_id            = aws_security_group.qa_identity["live"].id
  referenced_security_group_id = aws_security_group.qa_identity["live"].id
  ip_protocol                  = "tcp"
  from_port                    = each.value
  to_port                      = each.value
}

resource "aws_vpc_security_group_egress_rule" "qa_identity_cluster" {
  for_each                     = aws_vpc_security_group_ingress_rule.qa_identity_cluster
  security_group_id            = aws_security_group.qa_identity["live"].id
  referenced_security_group_id = aws_security_group.qa_identity["live"].id
  ip_protocol                  = "tcp"
  from_port                    = each.value.from_port
  to_port                      = each.value.to_port
}

resource "aws_cloudwatch_log_group" "qa_identity" {
  for_each          = local.qa_identity
  name              = "/ecs/${local.identity_name}"
  retention_in_days = 7
}

locals {
  # Also used by realm.tf. Never read them back from the task definition: AWS adds fields when it creates it, and the plan of the
  # other task then stops being valid halfway through the apply.
  identity_containers = { for key, value in local.qa_identity : key => [
    {
      name       = "rds-ca"
      image      = "docker.io/library/python@sha256:f78d4aeebc7903c6a445e7480e2d765dc0f67e6d235564e66f1f556172e60612"
      essential  = false
      entryPoint = ["python", "-c"]
      command = [<<-PY
        import hashlib, pathlib, urllib.request
        with urllib.request.urlopen('https://truststore.pki.rds.amazonaws.com/${var.aws_region}/${var.aws_region}-bundle.pem', timeout=20) as response:
            ca = response.read(1000000)
        if hashlib.sha256(ca).hexdigest() != '${value.rds_ca_sha256}':
            raise SystemExit('Unexpected RDS CA fingerprint')
        path = pathlib.Path('/run/rds-ca/rds.pem')
        path.write_bytes(ca)
        path.chmod(0o644)
      PY
      ]
      mountPoints = [{ sourceVolume = "rds-ca", containerPath = "/run/rds-ca", readOnly = false }]
    },
    {
      name       = "identity"
      image      = "${local.repository_urls["identity-service"]}@${value.digest}"
      essential  = true
      entryPoint = ["/opt/keycloak/bin/kc.sh"]
      # The realm is imported only if it does not exist. realm.tf applies later changes.
      command      = ["start", "--optimized", "--import-realm"]
      dependsOn    = [{ containerName = "rds-ca", condition = "SUCCESS" }]
      portMappings = [{ containerPort = 8080, protocol = "tcp" }]
      mountPoints  = [{ sourceVolume = "rds-ca", containerPath = "/run/rds-ca", readOnly = true }]
      environment = [for name, setting in {
        KC_DB_URL                 = "jdbc:postgresql://${one(module.postgres_rds[*].address)}:5432/keycloak?sslmode=verify-full&sslrootcert=/run/rds-ca/rds.pem&connectTimeout=5"
        KC_DB_USERNAME            = "keycloak"
        KC_HOSTNAME               = "https://${local.qa_identity_origin}/auth"
        KC_HOSTNAME_STRICT        = "true"
        KC_HTTP_ENABLED           = "true"
        KC_HTTP_RELATIVE_PATH     = "/auth"
        KC_PROXY_HEADERS          = "xforwarded"
        KC_CACHE                  = "ispn"
        KC_CACHE_STACK            = "jdbc-ping"
        KC_DB_POOL_MAX_SIZE       = "8"
        AWS_EC2_METADATA_DISABLED = "true"
      } : { name = name, value = setting }]
      secrets = [{
        name      = "KC_DB_PASSWORD"
        valueFrom = value.database_password_arn
      }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.qa_identity[key].name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "identity"
        }
      }
    }
  ] }
}

resource "aws_ecs_task_definition" "qa_identity" {
  lifecycle {
    create_before_destroy = true
  }

  for_each                 = local.qa_identity
  family                   = local.identity_name
  requires_compatibilities = ["FARGATE"]
  execution_role_arn       = each.value.execution_role_arn
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 3072

  volume {
    name = "rds-ca"
  }

  container_definitions = jsonencode(local.identity_containers[each.key])
}

resource "aws_lb_target_group" "qa_identity" {
  for_each             = local.qa_identity
  name                 = "${local.identity_name}-ecs"
  vpc_id               = local.network.vpc_id
  target_type          = "ip"
  port                 = 8080
  protocol             = "HTTP"
  deregistration_delay = local.deregistration_delay
  health_check {
    path    = "/auth/realms/huellamap/.well-known/openid-configuration"
    matcher = "200"
  }
}

resource "aws_lb_listener_rule" "qa_identity" {
  for_each     = { for key, config in local.qa_identity : key => config if config.forward_auth }
  listener_arn = module.load_balancer.https_listener_arn
  priority     = 240
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.qa_identity[each.key].arn
  }
  condition {
    host_header {
      values = [local.qa_identity_origin]
    }
  }
  condition {
    path_pattern {
      values = ["/auth", "/auth/*"]
    }
  }
}

resource "aws_ecs_service" "qa_identity" {
  for_each                          = local.qa_identity
  name                              = local.identity_name
  cluster                           = one(aws_ecs_cluster.identity[*].arn)
  task_definition                   = aws_ecs_task_definition.qa_identity[each.key].arn
  launch_type                       = "FARGATE"
  desired_count                     = each.value.desired_count
  health_check_grace_period_seconds = each.value.forward_auth ? 180 : null
  enable_execute_command            = false

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = local.network.public_subnet_ids
    security_groups  = [aws_security_group.qa_identity[each.key].id]
    assign_public_ip = true
  }

  dynamic "load_balancer" {
    for_each = each.value.forward_auth ? [1] : []
    content {
      target_group_arn = aws_lb_target_group.qa_identity[each.key].arn
      container_name   = "identity"
      container_port   = 8080
    }
  }

  depends_on = [aws_lb_listener_rule.qa_identity, terraform_data.clean_ecs_bootstrap]
}
