resource "aws_security_group" "alb" {
  name        = "${local.name}-alb"
  description = "Internal ALB for synthetic Reports acceptance"
  vpc_id      = var.network.vpc
}

resource "aws_vpc_security_group_ingress_rule" "alb_probe" {
  security_group_id            = aws_security_group.alb.id
  referenced_security_group_id = var.network.probe_group
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_vpc_security_group_ingress_rule" "alb_gateway" {
  security_group_id            = aws_security_group.alb.id
  referenced_security_group_id = "sg-07c63e802a4b2446a"
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_vpc_security_group_egress_rule" "probe_alb" {
  security_group_id            = var.network.probe_group
  referenced_security_group_id = aws_security_group.alb.id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_vpc_security_group_ingress_rule" "tasks_from_alb" {
  security_group_id            = aws_security_group.tasks.id
  referenced_security_group_id = aws_security_group.alb.id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_vpc_security_group_egress_rule" "alb_targets" {
  security_group_id            = aws_security_group.alb.id
  referenced_security_group_id = aws_security_group.tasks.id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_lb" "pilot" {
  name               = "hm36-reports-storage-pilot"
  internal           = true
  load_balancer_type = "application"
  security_groups    = [aws_security_group.alb.id]
  subnets            = var.network.subnets
}

resource "aws_lb_target_group" "pilot" {
  name        = "hm36-reports-storage-pilot"
  vpc_id      = var.network.vpc
  target_type = "ip"
  port        = 8080
  protocol    = "HTTP"

  health_check {
    path                = "/actuator/health"
    interval            = 15
    healthy_threshold   = 2
    unhealthy_threshold = 2
    matcher             = "200"
  }
  deregistration_delay = 15
}

resource "aws_lb_listener" "pilot" {
  load_balancer_arn = aws_lb.pilot.arn
  port              = 8080
  protocol          = "HTTP"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.pilot.arn
  }
}

output "reports_pilot" {
  value = {
    alb_dns      = aws_lb.pilot.dns_name
    listener_arn = aws_lb_listener.pilot.arn
    target_arn   = aws_lb_target_group.pilot.arn
    service      = aws_ecs_service.reports.name
  }
}
