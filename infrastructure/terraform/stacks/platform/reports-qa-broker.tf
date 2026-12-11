variable "qa_reports_broker" {
  description = "Enable the redundant QA storage intermediary before enabling Reports ECS."
  type        = bool
  default     = false
}

locals {
  qa_reports_broker   = var.qa_reports_broker ? { live = true } : {}
  reports_broker_name = "huellamap-qa-reports-broker"
  broker_subnets = var.qa_reports_broker ? {
    a = module.networking.public_subnet_ids[0]
    b = module.networking.public_subnet_ids[1]
  } : {}
}

data "aws_subnet" "qa_reports_broker" {
  for_each = local.broker_subnets
  id       = each.value
}

resource "terraform_data" "qa_reports_broker_guard" {
  for_each = local.qa_reports_broker
  lifecycle {
    precondition {
      condition = (
        var.environment == "qa" && var.expected_account_id == "485209667102" && var.aws_region == "us-east-1" &&
        data.aws_subnet.qa_reports_broker["a"].availability_zone_id != data.aws_subnet.qa_reports_broker["b"].availability_zone_id
      )
      error_message = "The redundant Reports intermediary is restricted to this QA account and requires two Availability Zones."
    }
  }
}

resource "aws_security_group" "qa_reports_broker_nlb" {
  for_each    = local.qa_reports_broker
  name        = "${local.reports_broker_name}-nlb"
  description = "Private Reports intermediary NLB"
  vpc_id      = module.networking.vpc_id
  tags        = var.extra_tags
  depends_on  = [terraform_data.qa_reports_broker_guard, terraform_data.account_guard]
}

resource "aws_security_group" "qa_reports_broker_host" {
  for_each    = local.qa_reports_broker
  name        = "${local.reports_broker_name}-host"
  description = "Reports intermediary hosts"
  vpc_id      = module.networking.vpc_id
  tags        = var.extra_tags
  depends_on  = [terraform_data.qa_reports_broker_guard, terraform_data.account_guard]
}

resource "aws_vpc_security_group_ingress_rule" "qa_reports_broker_host" {
  for_each                     = local.qa_reports_broker
  security_group_id            = aws_security_group.qa_reports_broker_host[each.key].id
  referenced_security_group_id = aws_security_group.qa_reports_broker_nlb[each.key].id
  ip_protocol                  = "tcp"
  from_port                    = 8443
  to_port                      = 8443
}

resource "aws_vpc_security_group_egress_rule" "qa_reports_broker_nlb" {
  for_each                     = local.qa_reports_broker
  security_group_id            = aws_security_group.qa_reports_broker_nlb[each.key].id
  referenced_security_group_id = aws_security_group.qa_reports_broker_host[each.key].id
  ip_protocol                  = "tcp"
  from_port                    = 8443
  to_port                      = 8443
}

resource "aws_vpc_security_group_egress_rule" "qa_reports_broker_https" {
  for_each          = local.qa_reports_broker
  security_group_id = aws_security_group.qa_reports_broker_host[each.key].id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_instance" "qa_reports_broker" {
  for_each                    = local.broker_subnets
  ami                         = var.compute_ami_id
  instance_type               = "t3.medium"
  subnet_id                   = each.value
  associate_public_ip_address = true
  vpc_security_group_ids      = [aws_security_group.qa_reports_broker_host["live"].id]
  iam_instance_profile        = "LabInstanceProfile"

  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  root_block_device {
    volume_size           = 16
    volume_type           = "gp3"
    encrypted             = true
    delete_on_termination = true
  }

  tags = merge(var.extra_tags, { Name = "${local.reports_broker_name}-${each.key}" })
}

resource "aws_lb" "qa_reports_broker" {
  for_each                         = local.qa_reports_broker
  name                             = local.reports_broker_name
  internal                         = true
  load_balancer_type               = "network"
  enable_cross_zone_load_balancing = true
  security_groups                  = [aws_security_group.qa_reports_broker_nlb[each.key].id]
  subnets                          = values(local.broker_subnets)
  tags                             = var.extra_tags
}

resource "aws_lb_target_group" "qa_reports_broker" {
  for_each    = local.qa_reports_broker
  name        = local.reports_broker_name
  vpc_id      = module.networking.vpc_id
  target_type = "instance"
  protocol    = "TCP"
  port        = 8443

  health_check {
    protocol            = "TCP"
    healthy_threshold   = 2
    unhealthy_threshold = 2
    interval            = 5
    timeout             = 2
  }

  tags = var.extra_tags
}

resource "aws_lb_listener" "qa_reports_broker" {
  for_each          = local.qa_reports_broker
  load_balancer_arn = aws_lb.qa_reports_broker[each.key].arn
  port              = 8443
  protocol          = "TCP"
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.qa_reports_broker[each.key].arn
  }
  tags = var.extra_tags
}

resource "aws_lb_target_group_attachment" "qa_reports_broker" {
  for_each         = aws_instance.qa_reports_broker
  target_group_arn = aws_lb_target_group.qa_reports_broker["live"].arn
  target_id        = each.value.id
}

output "qa_reports_broker" {
  value = var.qa_reports_broker ? {
    origin            = "https://${aws_lb.qa_reports_broker["live"].dns_name}:8443"
    security_group_id = aws_security_group.qa_reports_broker_nlb["live"].id
    instances         = { for key, host in aws_instance.qa_reports_broker : key => host.id }
  } : null
}
