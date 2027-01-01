resource "aws_security_group" "task" {
  name        = "${aws_ecs_cluster.this.name}-task"
  description = "Reports Fargate tasks"
  vpc_id      = var.vpc_id
  tags        = var.tags
}

resource "aws_vpc_security_group_ingress_rule" "task_from_alb" {
  security_group_id            = aws_security_group.task.id
  referenced_security_group_id = var.alb_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = local.port
  to_port                      = local.port
}

resource "aws_vpc_security_group_egress_rule" "alb_to_task" {
  security_group_id            = var.alb_security_group_id
  referenced_security_group_id = aws_security_group.task.id
  ip_protocol                  = "tcp"
  from_port                    = local.port
  to_port                      = local.port
}

resource "aws_vpc_security_group_egress_rule" "task_https" {
  security_group_id = aws_security_group.task.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_egress_rule" "task_to_data" {
  for_each = local.synthetic || local.intermediary ? toset([]) : toset([for port in var.data_ports : tostring(port)])

  security_group_id            = aws_security_group.task.id
  referenced_security_group_id = var.data_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = tonumber(each.key)
  to_port                      = tonumber(each.key)
}

resource "aws_vpc_security_group_ingress_rule" "data_from_task" {
  for_each = aws_vpc_security_group_egress_rule.task_to_data

  security_group_id            = var.data_security_group_id
  referenced_security_group_id = aws_security_group.task.id
  ip_protocol                  = "tcp"
  from_port                    = each.value.from_port
  to_port                      = each.value.to_port
}

resource "aws_lb_target_group" "this" {
  name                 = aws_ecs_cluster.this.name
  vpc_id               = var.vpc_id
  target_type          = "ip"
  port                 = local.port
  protocol             = "HTTP"
  deregistration_delay = var.deregistration_delay

  health_check {
    path     = local.synthetic ? "/health" : local.intermediary ? "/actuator/health" : "/actuator/health/readiness"
    matcher  = "200"
    interval = 15
  }

  tags = var.tags
}

# ECS requires an associated target group. This listener has no SG ingress;
# the existing HTTP and HTTPS listeners keep their current routes and behavior.
resource "aws_lb_listener" "pilot" {
  count             = local.intermediary ? 0 : 1
  load_balancer_arn = var.alb_arn
  port              = var.closed_listener_port
  protocol          = "HTTP"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.this.arn
  }

  tags = var.tags
}


moved {
  from = aws_lb_listener.pilot
  to   = aws_lb_listener.pilot[0]
}
