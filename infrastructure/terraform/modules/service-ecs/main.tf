# A Fargate task of the services of HM-68, with one or more containers, and optionally its ECS service and its rules in the
# private load balancer. Search, Analytics and Map use projection-ecs, and Reports has its own module.
locals {
  http    = var.http == null ? {} : { live = var.http }
  service = var.desired_count == null ? {} : { live = var.desired_count }
  storage = "storage-credentials"
  log = { for name in concat([for item in var.containers : item.name], [local.storage]) : name => {
    logDriver = "awslogs"
    options = {
      awslogs-group         = aws_cloudwatch_log_group.this.name
      awslogs-region        = var.region
      awslogs-stream-prefix = name
    }
  } }
  launch = replace(file("${path.module}/launch.sh"), "\r\n", "\n")
  containers = [for item in var.containers : merge({
    name      = item.name
    image     = item.image
    essential = item.essential
    environment = [for name, value in merge(item.environment, { AWS_EC2_METADATA_DISABLED = "true" }, var.storage == null ? {} : {
      AWS_CONTAINER_CREDENTIALS_FULL_URI = "http://127.0.0.1:9100/"
    }) : { name = name, value = value }]
    secrets          = [for name, arn in item.secrets : { name = name, valueFrom = arn }]
    logConfiguration = local.log[item.name]
    dependsOn = concat(
      item.after == null ? [] : [{ containerName = item.after, condition = "SUCCESS" }],
      var.storage == null ? [] : [{ containerName = local.storage, condition = "HEALTHY" }],
    )
    },
    item.http ? { portMappings = [{ containerPort = 8080, protocol = "tcp" }] } : {},
    item.command == null ? {} : { command = item.command },
    item.launch ? { entryPoint = ["/bin/sh", "-c", local.launch, "launch"] } : {},
  )]
  sidecar = var.storage == null ? [] : [{
    name             = local.storage
    image            = var.storage.image
    essential        = true
    entryPoint       = ["python", "-c"]
    command          = [replace(file("${path.module}/storage-credentials.py"), "\r\n", "\n")]
    environment      = [{ name = "STORAGE_URL", value = var.storage.url }]
    secrets          = [for name, arn in { STORAGE_CA = var.storage.ca_arn, STORAGE_CERTIFICATE = var.storage.certificate_arn, STORAGE_KEY = var.storage.key_arn } : { name = name, valueFrom = arn }]
    logConfiguration = local.log[local.storage]
    healthCheck = {
      command     = ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9100/', timeout=8)"]
      interval    = 30
      timeout     = 10
      retries     = 3
      startPeriod = 30
    }
  }]
}

resource "aws_cloudwatch_log_group" "this" {
  name              = "/ecs/${var.name}"
  retention_in_days = 14
  tags              = var.tags
}

resource "aws_security_group" "task" {
  name        = var.name
  description = "Tasks of ${var.name}"
  vpc_id      = var.vpc_id
  tags        = var.tags
}

resource "aws_vpc_security_group_egress_rule" "internet" {
  for_each          = toset([for port in var.public_ports : tostring(port)])
  security_group_id = aws_security_group.task.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = tonumber(each.key)
  to_port           = tonumber(each.key)
}

resource "aws_vpc_security_group_egress_rule" "peer" {
  for_each                     = var.peers
  security_group_id            = aws_security_group.task.id
  referenced_security_group_id = each.value.security_group_id
  ip_protocol                  = "tcp"
  from_port                    = each.value.port
  to_port                      = each.value.port
}

resource "aws_vpc_security_group_ingress_rule" "peer" {
  for_each                     = var.peers
  security_group_id            = each.value.security_group_id
  referenced_security_group_id = aws_security_group.task.id
  ip_protocol                  = "tcp"
  from_port                    = each.value.port
  to_port                      = each.value.port
}

resource "aws_vpc_security_group_ingress_rule" "http" {
  for_each                     = local.http
  security_group_id            = aws_security_group.task.id
  referenced_security_group_id = each.value.security_group_id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_vpc_security_group_egress_rule" "http" {
  for_each                     = local.http
  security_group_id            = each.value.security_group_id
  referenced_security_group_id = aws_security_group.task.id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_lb_target_group" "this" {
  for_each             = local.http
  name                 = var.name
  vpc_id               = var.vpc_id
  target_type          = "ip"
  port                 = 8080
  protocol             = "HTTP"
  deregistration_delay = 30
  tags                 = var.tags

  health_check {
    path    = each.value.health_path
    matcher = "200"
  }
}

resource "aws_lb_listener_rule" "this" {
  for_each     = var.http == null ? {} : var.http.rules
  listener_arn = var.http.listener_arn
  priority     = tonumber(each.key)
  tags         = var.tags

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.this["live"].arn
  }
  condition {
    path_pattern { values = each.value.paths }
  }
  condition {
    http_request_method { values = each.value.methods }
  }
}

resource "aws_ecs_task_definition" "this" {
  family                   = var.name
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.cpu
  memory                   = var.memory
  execution_role_arn       = var.execution_role_arn
  tags                     = var.tags

  container_definitions = jsonencode(concat(local.sidecar, local.containers))

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_ecs_service" "this" {
  for_each                          = local.service
  name                              = var.name
  cluster                           = var.cluster_arn
  task_definition                   = aws_ecs_task_definition.this.arn
  desired_count                     = each.value
  launch_type                       = "FARGATE"
  health_check_grace_period_seconds = var.http == null ? null : 180
  enable_execute_command            = false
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

  dynamic "load_balancer" {
    for_each = aws_lb_target_group.this
    content {
      target_group_arn = load_balancer.value.arn
      container_name   = one([for item in var.containers : item.name if item.http])
      container_port   = 8080
    }
  }

  depends_on = [
    aws_lb_listener_rule.this,
    aws_vpc_security_group_egress_rule.internet,
    aws_vpc_security_group_egress_rule.peer,
    aws_vpc_security_group_ingress_rule.peer,
    aws_vpc_security_group_egress_rule.http,
    aws_vpc_security_group_ingress_rule.http,
  ]
}

output "security_group_id" {
  value = aws_security_group.task.id
}
output "task_definition_arn" {
  value = aws_ecs_task_definition.this.arn
}
output "deployment" {
  value = {
    cluster          = var.cluster_arn
    service          = one([for service in aws_ecs_service.this : service.name])
    task_definition  = aws_ecs_task_definition.this.arn
    target_group_arn = one([for group in aws_lb_target_group.this : group.arn])
  }
}
output "task" {
  value = {
    task_role_arn         = aws_ecs_task_definition.this.task_role_arn
    container_definitions = aws_ecs_task_definition.this.container_definitions
  }
}
