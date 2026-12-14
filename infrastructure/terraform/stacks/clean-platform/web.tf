# Web on Fargate. It receives every public path that no other service claims. Search and Analytics go through the
# HTTP API, so the browser uses one origin and the same image works in every environment.
variable "web_ecs" {
  description = "Web container. Its image is release_images[\"web\"], built by scripts/web_image.py."
  type = object({
    execution_role_arn = string
    desired_count      = optional(number, 1)
  })
  default = null
  validation {
    condition     = var.web_ecs == null ? true : contains([0, 1, 2], var.web_ecs.desired_count)
    error_message = "Use 0, 1 or 2 web tasks."
  }
}

locals {
  web      = var.web_ecs == null ? {} : { live = var.web_ecs }
  web_name = "${var.project_name}-${var.environment}-web"
}

resource "aws_security_group" "web" {
  for_each    = local.web
  name        = local.web_name
  description = "Web tasks, reachable only from the public load balancer"
  vpc_id      = module.networking.vpc_id
  tags        = var.extra_tags

  lifecycle {
    precondition {
      condition = (
        var.identity_ecs != null && var.reports_http_api != null && var.lb_https_enabled &&
        contains(keys(var.ecr_repositories), "web") &&
        startswith(each.value.execution_role_arn, "arn:aws:iam::${var.expected_account_id}:role/")
      )
      error_message = "The web requires HTTPS, Identity, the HTTP API, its registry and an execution role of the same account."
    }
  }
}

resource "aws_vpc_security_group_ingress_rule" "web" {
  for_each                     = local.web
  security_group_id            = aws_security_group.web[each.key].id
  referenced_security_group_id = module.security.alb_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_vpc_security_group_egress_rule" "web_alb" {
  for_each                     = local.web
  security_group_id            = module.security.alb_security_group_id
  referenced_security_group_id = aws_security_group.web[each.key].id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_vpc_security_group_egress_rule" "web_https" {
  for_each          = local.web
  security_group_id = aws_security_group.web[each.key].id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_cloudwatch_log_group" "web" {
  for_each          = local.web
  name              = "/ecs/${local.web_name}"
  retention_in_days = 7
  tags              = var.extra_tags
}

resource "aws_ecs_task_definition" "web" {
  for_each                 = local.web
  family                   = local.web_name
  requires_compatibilities = ["FARGATE"]
  execution_role_arn       = each.value.execution_role_arn
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  tags                     = var.extra_tags

  container_definitions = jsonencode([{
    name         = "web"
    image        = "${module.ecr.repository_urls["web"]}@${lookup(var.release_images, "web", "")}"
    essential    = true
    portMappings = [{ containerPort = 8080, protocol = "tcp" }]
    environment  = [{ name = "API_URL", value = trimsuffix(one(module.reports_http_api[*].url), "/") }]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.web[each.key].name
        awslogs-region        = var.aws_region
        awslogs-stream-prefix = "web"
      }
    }
  }])

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_lb_target_group" "web" {
  for_each             = local.web
  name                 = local.web_name
  vpc_id               = module.networking.vpc_id
  target_type          = "ip"
  port                 = 8080
  protocol             = "HTTP"
  deregistration_delay = 30
  tags                 = var.extra_tags

  health_check {
    path    = "/health"
    matcher = "200"
  }
}

# Lowest priority: Identity (240) and Reports (241) keep their own paths.
resource "aws_lb_listener_rule" "web" {
  for_each     = local.web
  listener_arn = module.load_balancer.https_listener_arn
  priority     = 900
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.web[each.key].arn
  }
  condition {
    host_header { values = [local.qa_identity_origin] }
  }
}

resource "aws_lb_listener_rule" "web_https_redirect" {
  for_each     = local.web
  listener_arn = module.load_balancer.http_listener_arn
  priority     = 900
  action {
    type = "redirect"
    redirect {
      protocol    = "HTTPS"
      port        = "443"
      status_code = "HTTP_301"
    }
  }
  condition {
    host_header { values = [local.qa_identity_origin] }
  }
}

resource "aws_ecs_service" "web" {
  for_each                          = local.web
  name                              = local.web_name
  cluster                           = one(aws_ecs_cluster.identity[*].arn)
  task_definition                   = aws_ecs_task_definition.web[each.key].arn
  launch_type                       = "FARGATE"
  desired_count                     = each.value.desired_count
  health_check_grace_period_seconds = 60
  enable_execute_command            = false
  tags                              = var.extra_tags

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = module.networking.public_subnet_ids
    security_groups  = [aws_security_group.web[each.key].id]
    assign_public_ip = true
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.web[each.key].arn
    container_name   = "web"
    container_port   = 8080
  }

  depends_on = [
    aws_lb_listener_rule.web,
    aws_vpc_security_group_ingress_rule.web,
    aws_vpc_security_group_egress_rule.web_alb,
    aws_vpc_security_group_egress_rule.web_https,
    terraform_data.clean_ecs_bootstrap,
  ]
}
