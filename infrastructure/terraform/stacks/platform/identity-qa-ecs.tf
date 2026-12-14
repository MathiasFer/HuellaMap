variable "identity_qa_ecs" {
  description = "QA Identity ECS resources. Keep desired count zero and routing disabled until the EC2 writer is fenced."
  type = object({
    digest        = string
    rds_ca_sha256 = string
    desired_count = optional(number, 0)
    forward_auth  = optional(bool, false)
  })
  default = null
  validation {
    condition = var.identity_qa_ecs == null ? true : (
      can(regex("^sha256:[a-f0-9]{64}$", var.identity_qa_ecs.digest)) &&
      can(regex("^[a-f0-9]{64}$", var.identity_qa_ecs.rds_ca_sha256)) &&
      contains([0, 1, 2], var.identity_qa_ecs.desired_count) &&
      (!var.identity_qa_ecs.forward_auth || var.identity_qa_ecs.desired_count > 0)
    )
    error_message = "Pin the digest and RDS CA; enable forwarding only with at least one task."
  }
}

locals {
  qa_identity = var.identity_qa_ecs == null ? {} : { live = merge(var.identity_qa_ecs, {
    digest = lookup(var.environment == "qa" ? var.qa_release_images : {}, "identity-service", var.identity_qa_ecs.digest)
  }) }
  qa_identity_origin = "qa.huellamap.dynv6.net"
}

data "aws_ssm_parameter" "qa_identity_compute" {
  for_each = {
    for key, config in local.qa_identity : key => config
    if config.desired_count > 0 && var.qa_ecs_require_ec2_fence
  }
  name = "/huellamap/qa/compute/activation/identity-service"
}

resource "aws_security_group" "qa_identity" {
  for_each = local.qa_identity
  name     = "huellamap-qa-identity-ecs"
  vpc_id   = module.networking.vpc_id
  lifecycle {
    precondition {
      condition     = var.environment == "qa" && var.expected_account_id == "485209667102" && var.aws_region == "us-east-1" && var.postgres_rds != null && var.identity_ecs_pilot != null
      error_message = "Identity cutover requires QA, the existing ECS cluster and active RDS."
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
  name              = "/ecs/huellamap-qa-identity"
  retention_in_days = 7
}

resource "aws_ecs_task_definition" "qa_identity" {
  lifecycle {
    create_before_destroy = true
  }

  for_each                 = local.qa_identity
  family                   = "huellamap-qa-identity"
  requires_compatibilities = ["FARGATE"]
  execution_role_arn       = "arn:aws:iam::485209667102:role/LabRole"
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 3072

  volume {
    name = "rds-ca"
  }

  container_definitions = jsonencode([
    {
      name       = "rds-ca"
      image      = "docker.io/library/python@sha256:f78d4aeebc7903c6a445e7480e2d765dc0f67e6d235564e66f1f556172e60612"
      essential  = false
      entryPoint = ["python", "-c"]
      command = [<<-PY
        import hashlib, pathlib, urllib.request
        with urllib.request.urlopen('https://truststore.pki.rds.amazonaws.com/us-east-1/us-east-1-bundle.pem', timeout=20) as response:
            ca = response.read(1000000)
        if hashlib.sha256(ca).hexdigest() != '${each.value.rds_ca_sha256}':
            raise SystemExit('Unexpected RDS CA fingerprint')
        path = pathlib.Path('/run/rds-ca/rds.pem')
        path.write_bytes(ca)
        path.chmod(0o644)
      PY
      ]
      mountPoints = [{ sourceVolume = "rds-ca", containerPath = "/run/rds-ca", readOnly = false }]
    },
    {
      name         = "identity"
      image        = "${module.ecr.repository_urls["identity-service"]}@${each.value.digest}"
      essential    = true
      entryPoint   = ["/opt/keycloak/bin/kc.sh"]
      command      = ["start", "--optimized"]
      dependsOn    = [{ containerName = "rds-ca", condition = "SUCCESS" }]
      portMappings = [{ containerPort = 8080, protocol = "tcp" }]
      mountPoints  = [{ sourceVolume = "rds-ca", containerPath = "/run/rds-ca", readOnly = true }]
      environment = [for name, value in {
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
      } : { name = name, value = value }]
      secrets = [{
        name      = "KC_DB_PASSWORD"
        valueFrom = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/rds/cutover/keycloak/DB_PASSWORD"
      }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.qa_identity[each.key].name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "identity"
        }
      }
    }
  ])
}

resource "aws_lb_target_group" "qa_identity" {
  for_each    = local.qa_identity
  name        = "huellamap-qa-identity-ecs"
  vpc_id      = module.networking.vpc_id
  target_type = "ip"
  port        = 8080
  protocol    = "HTTP"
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
  name                              = "huellamap-qa-identity"
  cluster                           = one(aws_ecs_cluster.identity_pilot[*].arn)
  task_definition                   = aws_ecs_task_definition.qa_identity[each.key].arn
  launch_type                       = "FARGATE"
  desired_count                     = each.value.desired_count
  health_check_grace_period_seconds = each.value.forward_auth ? 180 : null
  enable_execute_command            = false

  lifecycle {
    precondition {
      condition     = each.value.desired_count == 0 || !var.qa_ecs_require_ec2_fence ? true : data.aws_ssm_parameter.qa_identity_compute[each.key].value == "ecs"
      error_message = "Do not start a live ECS writer until EC2 has been fenced and the marker is ecs."
    }
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = module.networking.public_subnet_ids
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

  depends_on = [aws_lb_listener_rule.qa_identity]
}
