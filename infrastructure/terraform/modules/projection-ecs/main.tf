locals {
  search = var.service == "search"
  prefix = upper(var.service)
  environments = merge({
    format("%s_DB_URL", local.prefix)                           = "jdbc:postgresql://${var.rds_host}:5432/${var.service}?sslmode=verify-full&sslrootcert=/app/rds/bundle.pem"
    format("%s_DB_USER", local.prefix)                          = var.config.database_user
    format("%s_CONSUMER_ENABLED", local.prefix)                 = tostring(var.config.consumer_enabled)
    format("%s_SWAGGER_UI_ENABLED", local.prefix)               = "false"
    KAFKA_BOOTSTRAP_SERVERS                                     = var.config.kafka_bootstrap
    OIDC_ISSUER_URI                                             = var.issuer
    OIDC_AUDIENCES                                              = var.service == "map" ? "map-service,reports-service" : "${var.service}-service"
    API_CORS_ORIGINS                                            = join(",", sort(tolist(var.config.cors_origins)))
    DB_POOL_SIZE                                                = "5"
    }, var.config.external_migrations ? { SPRING_FLYWAY_ENABLED = "false" } : {}, local.search ? {
    SEARCH_ELASTICSEARCH_URIS                                   = var.config.elasticsearch_url
    SEARCH_ELASTICSEARCH_USERNAME                               = var.config.elasticsearch_user
    SEARCH_INDEX_READ_ALIAS                                     = "${var.name}-reports"
    SEARCH_INDEX_INITIAL                                        = "huellamap-reports-${trimprefix(var.name, "huellamap-")}-v1"
    } : {}, local.search && var.config.elasticsearch_ca_arn != null ? {
    SPRING_ELASTICSEARCH_RESTCLIENT_SSL_BUNDLE = "qasearch"
    } : {}, var.config.kafka_tls != null ? {
    SPRING_KAFKA_SECURITY_PROTOCOL    = "SSL"
    SPRING_KAFKA_SSL_TRUST_STORE_TYPE = "PEM"
    SPRING_KAFKA_SSL_KEY_STORE_TYPE   = "PEM"
  } : {}, var.metrics ? { OBS_PROMETHEUS_ENABLED = "true", MANAGEMENT_ENDPOINTS_WEB_EXPOSURE_INCLUDE = "health,info,prometheus" } : {})
  secrets = merge({
    format("%s_DB_PASSWORD", local.prefix) = var.config.database_secret_arn
    }, local.search ? { SEARCH_ELASTICSEARCH_PASSWORD = var.config.elasticsearch_secret } : {},
    local.search && var.config.elasticsearch_ca_arn != null ? {
      SPRING_SSL_BUNDLE_PEM_QASEARCH_TRUSTSTORE_CERTIFICATE = var.config.elasticsearch_ca_arn
      } : {}, var.config.kafka_tls != null ? {
      SPRING_KAFKA_SSL_TRUST_STORE_CERTIFICATES    = var.config.kafka_tls.ca_arn
      SPRING_KAFKA_SSL_KEY_STORE_CERTIFICATE_CHAIN = var.config.kafka_tls.certificate_arn
      SPRING_KAFKA_SSL_KEY_STORE_KEY               = var.config.kafka_tls.key_arn
  } : {})
  # With mutual TLS the task reaches only the broker's TLS listener.
  data_ports = merge({ kafka = var.config.kafka_tls != null ? var.config.kafka_tls.port : var.kafka_port }, local.search ? { elasticsearch = var.config.elasticsearch_port } : {})
}

resource "aws_cloudwatch_log_group" "this" {
  name              = "/ecs/${var.name}"
  retention_in_days = 14
  tags              = var.tags
}

resource "aws_security_group" "task" {
  name        = var.name
  description = "Projection traffic from the private HTTPS ALB"
  vpc_id      = var.vpc_id
  tags        = var.tags
}

resource "aws_vpc_security_group_ingress_rule" "task_from_origin" {
  security_group_id            = aws_security_group.task.id
  referenced_security_group_id = var.origin_sg_id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_vpc_security_group_egress_rule" "origin_to_task" {
  security_group_id            = var.origin_sg_id
  referenced_security_group_id = aws_security_group.task.id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_vpc_security_group_egress_rule" "task_to_rds" {
  security_group_id            = aws_security_group.task.id
  referenced_security_group_id = var.rds_sg_id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_vpc_security_group_ingress_rule" "rds_from_task" {
  security_group_id            = var.rds_sg_id
  referenced_security_group_id = aws_security_group.task.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_vpc_security_group_egress_rule" "task_to_data" {
  for_each                     = local.data_ports
  security_group_id            = aws_security_group.task.id
  referenced_security_group_id = var.data_sg_id
  ip_protocol                  = "tcp"
  from_port                    = each.value
  to_port                      = each.value
}

resource "aws_vpc_security_group_ingress_rule" "data_from_task" {
  for_each                     = local.data_ports
  security_group_id            = var.data_sg_id
  referenced_security_group_id = aws_security_group.task.id
  ip_protocol                  = "tcp"
  from_port                    = each.value
  to_port                      = each.value
}

resource "aws_vpc_security_group_egress_rule" "task_https" {
  security_group_id = aws_security_group.task.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  description       = "ECR, SSM, CloudWatch and issuer JWKS over HTTPS"
}

resource "aws_lb_target_group" "this" {
  name                 = var.name
  vpc_id               = var.vpc_id
  port                 = 8080
  protocol             = "HTTP"
  target_type          = "ip"
  deregistration_delay = var.deregistration_delay
  tags                 = var.tags

  health_check {
    path    = "/actuator/health/readiness"
    matcher = "200"
  }
}

resource "aws_lb_listener_rule" "this" {
  for_each     = var.paths
  listener_arn = var.origin_listener_arn
  priority     = { search = 250, analytics = 251, map = 260 }[var.service] + index(sort(tolist(var.paths)), each.key)
  tags         = var.tags

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.this.arn
  }

  condition {
    path_pattern {
      values = [each.key]
    }
  }

  condition {
    http_request_method {
      values = ["GET", "OPTIONS"]
    }
  }
}

resource "aws_ecs_task_definition" "this" {
  lifecycle {
    create_before_destroy = true
  }

  family                   = var.name
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.config.cpu
  memory                   = var.config.memory
  execution_role_arn       = var.config.execution_role_arn
  tags                     = var.tags

  container_definitions = jsonencode([{
    name         = var.service
    image        = "${var.repository_url}@${var.config.image_digest}"
    essential    = true
    portMappings = [{ containerPort = 8080, protocol = "tcp" }]
    environment  = [for name, value in local.environments : { name = name, value = value }]
    secrets      = [for name, value in local.secrets : { name = name, valueFrom = value }]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.this.name
        awslogs-region        = var.region
        awslogs-stream-prefix = var.service
      }
    }
  }])
}

resource "aws_ecs_service" "this" {
  name                              = var.name
  cluster                           = var.cluster_arn
  task_definition                   = aws_ecs_task_definition.this.arn
  desired_count                     = var.config.desired_count
  launch_type                       = "FARGATE"
  health_check_grace_period_seconds = 90
  tags                              = var.tags

  network_configuration {
    subnets          = var.subnet_ids
    security_groups  = [aws_security_group.task.id]
    assign_public_ip = true
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.this.arn
    container_name   = var.service
    container_port   = 8080
  }

  depends_on = [
    aws_lb_listener_rule.this,
    aws_vpc_security_group_ingress_rule.task_from_origin,
    aws_vpc_security_group_egress_rule.origin_to_task,
    aws_vpc_security_group_egress_rule.task_to_rds,
    aws_vpc_security_group_ingress_rule.rds_from_task,
    aws_vpc_security_group_egress_rule.task_to_data,
    aws_vpc_security_group_ingress_rule.data_from_task,
    aws_vpc_security_group_egress_rule.task_https,
  ]
}

output "security_group_id" {
  value = aws_security_group.task.id
}

output "deployment" {
  value = {
    cluster          = var.cluster_arn
    service          = aws_ecs_service.this.name
    task_definition  = aws_ecs_task_definition.this.arn
    target_group_arn = aws_lb_target_group.this.arn
  }
}
