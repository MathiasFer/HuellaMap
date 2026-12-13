resource "aws_security_group" "origin" {
  name        = "${var.name}-origin"
  description = "Private Reports ALB origin for the QA VPC Link"
  vpc_id      = var.vpc_id
  tags        = var.tags
}

resource "aws_vpc_security_group_ingress_rule" "origin_https" {
  security_group_id            = aws_security_group.origin.id
  referenced_security_group_id = aws_security_group.link.id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}

resource "aws_vpc_security_group_egress_rule" "origin_to_app" {
  security_group_id            = aws_security_group.origin.id
  referenced_security_group_id = var.app_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_vpc_security_group_ingress_rule" "app_from_origin" {
  security_group_id            = var.app_security_group_id
  referenced_security_group_id = aws_security_group.origin.id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_lb" "origin" {
  name               = "${var.name}-in"
  internal           = true
  load_balancer_type = "application"
  subnets            = var.private_subnet_ids
  security_groups    = [aws_security_group.origin.id]
  tags               = var.tags
}

resource "aws_lb_target_group" "origin" {
  name        = "${var.name}-in"
  port        = 8080
  protocol    = "HTTP"
  vpc_id      = var.vpc_id
  target_type = "instance"

  health_check {
    path    = "/"
    matcher = "200"
  }

  tags = var.tags
}

resource "aws_lb_listener" "origin" {
  load_balancer_arn = aws_lb.origin.arn
  port              = 443
  protocol          = "HTTPS"
  certificate_arn   = var.certificate_arn
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.origin.arn
  }

  depends_on = [
    aws_vpc_security_group_ingress_rule.origin_https,
    aws_vpc_security_group_egress_rule.origin_to_app,
    aws_vpc_security_group_ingress_rule.app_from_origin,
  ]
}

output "target_group_arn" {
  description = "Internal origin target group to attach to the existing application ASG."
  value       = aws_lb_target_group.origin.arn
  depends_on  = [aws_lb_listener.origin]
}


output "origin_listener_arn" {
  value = aws_lb_listener.origin.arn
}

output "origin_security_group_id" {
  value = aws_security_group.origin.id
}
