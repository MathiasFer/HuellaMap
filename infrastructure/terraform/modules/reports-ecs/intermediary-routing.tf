locals {
  intermediary_routes = var.intermediary_routes == null ? {} : { live = var.intermediary_routes }
  # Reports also serves /api/geocoding/* (SecurityConfig); once forwarded, EC2 no longer runs Reports.
  reports_paths = try(var.intermediary_routes.forward, false) ? jsondecode(file("${path.module}/serving-paths.json")) : ["/__hm36_reports_parked"]
}

resource "aws_lb_target_group" "intermediary_api" {
  for_each             = local.intermediary_routes
  name                 = "${var.name}-api"
  vpc_id               = var.vpc_id
  target_type          = "ip"
  port                 = local.port
  protocol             = "HTTP"
  deregistration_delay = var.deregistration_delay

  health_check {
    path     = "/actuator/health"
    matcher  = "200"
    interval = 15
  }

  tags       = var.tags
  depends_on = [terraform_data.guard]
}

# Internal operation of the Organization Service (HM-81). It answers before the rule that publishes /api/reports/*.
resource "aws_lb_listener_rule" "internal_operation" {
  for_each     = { for key, route in local.intermediary_routes : key => route if route.forward }
  listener_arn = each.value.public_listener_arn
  priority     = 239

  action {
    type = "fixed-response"
    fixed_response {
      content_type = "text/plain"
      status_code  = "404"
    }
  }
  condition {
    path_pattern { values = ["/api/reports/organization-reports*"] }
  }
}

resource "aws_lb_listener_rule" "intermediary_public" {
  for_each     = local.intermediary_routes
  listener_arn = each.value.public_listener_arn
  priority     = 241

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.this.arn
  }
  condition {
    host_header { values = [each.value.public_hostname] }
  }
  condition {
    path_pattern { values = local.reports_paths }
  }
}

resource "aws_lb_listener_rule" "intermediary_api" {
  for_each     = local.intermediary_routes
  listener_arn = each.value.private_listener_arn
  priority     = 241

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.intermediary_api[each.key].arn
  }
  condition {
    path_pattern { values = local.reports_paths }
  }
}

resource "aws_vpc_security_group_ingress_rule" "intermediary_from_api" {
  for_each                     = local.intermediary_routes
  security_group_id            = aws_security_group.task.id
  referenced_security_group_id = each.value.private_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = local.port
  to_port                      = local.port
}

resource "aws_vpc_security_group_egress_rule" "intermediary_api_to_task" {
  for_each                     = local.intermediary_routes
  security_group_id            = each.value.private_security_group_id
  referenced_security_group_id = aws_security_group.task.id
  ip_protocol                  = "tcp"
  from_port                    = local.port
  to_port                      = local.port
}
