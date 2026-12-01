locals {
  name_prefix = "${var.project_name}-${var.environment}"

  app_port_map  = { for port in distinct(var.app_ports) : tostring(port) => port }
  data_port_map = { for port in distinct(var.data_ports) : tostring(port) => port }

  alb_ingress_rules = length(var.alb_ingress_cidr_blocks) == 0 || length(var.alb_listener_ports) == 0 ? {} : merge([
    for port in distinct(var.alb_listener_ports) : {
      for cidr in distinct(var.alb_ingress_cidr_blocks) :
      "${port}-${replace(cidr, "/", "_")}" => {
        port = port
        cidr = cidr
      }
    }
  ]...)
}

resource "aws_security_group" "alb" {
  name        = "${local.name_prefix}-alb"
  description = "Application Load Balancer - internet facing listeners"
  vpc_id      = var.vpc_id

  tags = merge(var.tags, {
    Name = "${local.name_prefix}-alb"
    Tier = "load-balancer"
  })
}

resource "aws_security_group" "app" {
  name        = "${local.name_prefix}-app"
  description = "Application tier - reachable only from the load balancer"
  vpc_id      = var.vpc_id

  tags = merge(var.tags, {
    Name = "${local.name_prefix}-app"
    Tier = "application"
  })
}

resource "aws_security_group" "data" {
  name        = "${local.name_prefix}-data"
  description = "Data tier - reachable only from the application tier"
  vpc_id      = var.vpc_id

  tags = merge(var.tags, {
    Name = "${local.name_prefix}-data"
    Tier = "data"
  })
}

resource "aws_security_group_rule" "alb_ingress" {
  for_each = local.alb_ingress_rules

  type              = "ingress"
  description       = "Listener port ${each.value.port} from ${each.value.cidr}"
  from_port         = each.value.port
  to_port           = each.value.port
  protocol          = "tcp"
  cidr_blocks       = [each.value.cidr]
  security_group_id = aws_security_group.alb.id
}

resource "aws_security_group_rule" "alb_egress_app" {
  for_each = local.app_port_map

  type                     = "egress"
  description              = "Forward application traffic to port ${each.value}"
  from_port                = each.value
  to_port                  = each.value
  protocol                 = "tcp"
  source_security_group_id = aws_security_group.app.id
  security_group_id        = aws_security_group.alb.id
}

resource "aws_security_group_rule" "app_ingress_from_alb" {
  for_each = local.app_port_map

  type                     = "ingress"
  description              = "Application port ${each.value} from the load balancer"
  from_port                = each.value
  to_port                  = each.value
  protocol                 = "tcp"
  source_security_group_id = aws_security_group.alb.id
  security_group_id        = aws_security_group.app.id
}

resource "aws_security_group_rule" "app_egress_data" {
  for_each = local.data_port_map

  type                     = "egress"
  description              = "Data tier port ${each.value}"
  from_port                = each.value
  to_port                  = each.value
  protocol                 = "tcp"
  source_security_group_id = aws_security_group.data.id
  security_group_id        = aws_security_group.app.id
}

resource "aws_security_group_rule" "app_egress_https" {
  for_each = toset(distinct(var.app_egress_cidr_blocks))

  type              = "egress"
  description       = "HTTPS egress to ${each.value}"
  from_port         = 443
  to_port           = 443
  protocol          = "tcp"
  cidr_blocks       = [each.value]
  security_group_id = aws_security_group.app.id
}

resource "aws_security_group_rule" "data_ingress_from_app" {
  for_each = local.data_port_map

  type                     = "ingress"
  description              = "Data tier port ${each.value} from the application tier"
  from_port                = each.value
  to_port                  = each.value
  protocol                 = "tcp"
  source_security_group_id = aws_security_group.app.id
  security_group_id        = aws_security_group.data.id
}

resource "aws_security_group_rule" "data_egress_https" {
  for_each = toset(distinct(var.data_egress_cidr_blocks))

  type              = "egress"
  description       = "HTTPS egress to ${each.value} for packages, container images and AWS APIs"
  from_port         = 443
  to_port           = 443
  protocol          = "tcp"
  cidr_blocks       = [each.value]
  security_group_id = aws_security_group.data.id
}
