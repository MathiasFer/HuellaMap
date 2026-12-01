locals {
  name_prefix = "${var.project_name}-${var.environment}"

  listener_default_action = {
    type             = var.default_action
    target_group_arn = var.default_action == "forward" ? aws_lb_target_group.this[var.default_target_group_key].arn : null
    message_body     = "HuellaMap ${var.environment} - OK"
  }
}

resource "aws_lb" "this" {
  name                             = "${local.name_prefix}-alb"
  load_balancer_type               = "application"
  internal                         = false
  ip_address_type                  = "ipv4"
  subnets                          = var.public_subnet_ids
  security_groups                  = [var.alb_security_group_id]
  idle_timeout                     = var.idle_timeout
  enable_deletion_protection       = var.enable_deletion_protection
  drop_invalid_header_fields       = var.drop_invalid_header_fields
  enable_http2                     = true
  enable_cross_zone_load_balancing = true

  tags = merge(var.tags, {
    Name = "${local.name_prefix}-alb"
    Tier = "load-balancer"
  })
}

resource "aws_lb_target_group" "this" {
  for_each = var.target_groups

  name     = "${local.name_prefix}-${each.key}-tg"
  port     = each.value.port
  protocol = each.value.protocol
  vpc_id   = var.vpc_id

  target_type                   = each.value.target_type
  deregistration_delay          = each.value.deregistration_delay
  load_balancing_algorithm_type = "round_robin"

  health_check {
    enabled             = true
    path                = each.value.health_check_path
    port                = each.value.health_check_port
    matcher             = each.value.health_check_matcher
    interval            = each.value.health_check_interval
    timeout             = each.value.health_check_timeout
    healthy_threshold   = each.value.healthy_threshold_count
    unhealthy_threshold = each.value.unhealthy_threshold_count
  }

  tags = merge(var.tags, {
    Name = "${local.name_prefix}-${each.key}-tg"
    Tier = "target-group"
  })
}

resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.this.arn
  port              = var.http_listener_port
  protocol          = "HTTP"

  default_action {
    type             = local.listener_default_action.type
    target_group_arn = local.listener_default_action.target_group_arn

    dynamic "fixed_response" {
      for_each = var.default_action == "fixed-response" ? [1] : []

      content {
        content_type = "text/plain"
        message_body = local.listener_default_action.message_body
        status_code  = "200"
      }
    }
  }

  tags = merge(var.tags, {
    Name = "${local.name_prefix}-http-listener"
  })
}

resource "aws_lb_listener" "https" {
  count = var.https_enabled ? 1 : 0

  load_balancer_arn = aws_lb.this.arn
  port              = var.https_listener_port
  protocol          = "HTTPS"
  certificate_arn   = var.certificate_arn
  ssl_policy        = var.tls_policy

  default_action {
    type             = local.listener_default_action.type
    target_group_arn = local.listener_default_action.target_group_arn

    dynamic "fixed_response" {
      for_each = var.default_action == "fixed-response" ? [1] : []

      content {
        content_type = "text/plain"
        message_body = local.listener_default_action.message_body
        status_code  = "200"
      }
    }
  }

  tags = merge(var.tags, {
    Name = "${local.name_prefix}-https-listener"
  })
}

resource "aws_lb_listener_rule" "this" {
  for_each = var.listener_rules

  listener_arn = aws_lb_listener.http.arn
  priority     = each.value.priority

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.this[each.value.target_group_key].arn
  }

  dynamic "condition" {
    for_each = length(each.value.host_headers) > 0 ? [each.value.host_headers] : []

    content {
      host_header {
        values = condition.value
      }
    }
  }

  dynamic "condition" {
    for_each = length(each.value.path_patterns) > 0 ? [each.value.path_patterns] : []

    content {
      path_pattern {
        values = condition.value
      }
    }
  }

  tags = merge(var.tags, {
    Name = "${local.name_prefix}-${each.key}-rule"
  })
}
