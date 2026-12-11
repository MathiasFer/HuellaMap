variable "redundant_broker" {
  description = "Opt in to the isolated two-AZ TCP NLB experiment. Neither target can access the live databases."
  type = object({
    alternate_subnet_id = string
  })
  default = null
}

locals {
  redundant_broker = var.redundant_broker == null ? {} : { pilot = var.redundant_broker }
}

data "aws_subnet" "broker_primary" {
  for_each = local.redundant_broker
  id       = aws_instance.broker.subnet_id
}

data "aws_subnet" "broker_secondary" {
  for_each = local.redundant_broker
  id       = each.value.alternate_subnet_id
}

resource "aws_security_group" "reports_storage_client" {
  for_each = local.redundant_broker
  name     = "${local.name}-reports-storage-client"
  vpc_id   = local.vpc
}

resource "aws_vpc_security_group_egress_rule" "reports_to_broker_nlb" {
  for_each                     = local.redundant_broker
  security_group_id            = aws_security_group.reports_storage_client[each.key].id
  referenced_security_group_id = aws_security_group.broker_nlb[each.key].id
  ip_protocol                  = "tcp"
  from_port                    = 8443
  to_port                      = 8443
}

resource "aws_security_group" "broker_nlb" {
  for_each = local.redundant_broker
  name     = "${local.name}-broker-nlb"
  vpc_id   = local.vpc
}

resource "aws_vpc_security_group_ingress_rule" "broker_nlb_from_reports" {
  for_each                     = local.redundant_broker
  security_group_id            = aws_security_group.broker_nlb[each.key].id
  referenced_security_group_id = aws_security_group.reports_storage_client[each.key].id
  ip_protocol                  = "tcp"
  from_port                    = 8443
  to_port                      = 8443
}

resource "aws_vpc_security_group_egress_rule" "broker_nlb_to_broker" {
  for_each                     = local.redundant_broker
  security_group_id            = aws_security_group.broker_nlb[each.key].id
  referenced_security_group_id = aws_security_group.broker.id
  ip_protocol                  = "tcp"
  from_port                    = 8443
  to_port                      = 8443
}

resource "aws_vpc_security_group_ingress_rule" "broker_from_nlb" {
  for_each                     = local.redundant_broker
  security_group_id            = aws_security_group.broker.id
  referenced_security_group_id = aws_security_group.broker_nlb[each.key].id
  ip_protocol                  = "tcp"
  from_port                    = 8443
  to_port                      = 8443
}

resource "aws_instance" "broker_secondary" {
  for_each                    = local.redundant_broker
  ami                         = aws_instance.broker.ami
  instance_type               = aws_instance.broker.instance_type
  subnet_id                   = data.aws_subnet.broker_secondary[each.key].id
  associate_public_ip_address = true
  vpc_security_group_ids      = [aws_security_group.broker.id]
  iam_instance_profile        = aws_instance.broker.iam_instance_profile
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
  tags = { Name = "${local.name}-secondary", Purpose = local.name, Temporary = "true" }
}

resource "aws_lb" "broker" {
  for_each                         = local.redundant_broker
  name                             = "${local.name}-broker"
  internal                         = true
  load_balancer_type               = "network"
  enable_cross_zone_load_balancing = true
  security_groups                  = [aws_security_group.broker_nlb[each.key].id]
  subnets                          = [data.aws_subnet.broker_primary[each.key].id, data.aws_subnet.broker_secondary[each.key].id]
  lifecycle {
    precondition {
      condition     = data.aws_subnet.broker_secondary[each.key].vpc_id == local.vpc && data.aws_subnet.broker_primary[each.key].availability_zone_id != data.aws_subnet.broker_secondary[each.key].availability_zone_id
      error_message = "The secondary broker must use a subnet in the same VPC and a different Availability Zone."
    }
  }
}

resource "aws_lb_target_group" "broker" {
  for_each    = local.redundant_broker
  name        = "${local.name}-broker"
  vpc_id      = local.vpc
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
}

resource "aws_lb_listener" "broker" {
  for_each          = local.redundant_broker
  load_balancer_arn = aws_lb.broker[each.key].arn
  port              = 8443
  protocol          = "TCP"
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.broker[each.key].arn
  }
}

resource "aws_lb_target_group_attachment" "broker_primary" {
  for_each         = local.redundant_broker
  target_group_arn = aws_lb_target_group.broker[each.key].arn
  target_id        = aws_instance.broker.id
}

resource "aws_lb_target_group_attachment" "broker_secondary" {
  for_each         = local.redundant_broker
  target_group_arn = aws_lb_target_group.broker[each.key].arn
  target_id        = aws_instance.broker_secondary[each.key].id
}

output "redundant_broker" {
  value = {
    for key, nlb in aws_lb.broker : key => {
      dns          = nlb.dns_name
      secondary    = aws_instance.broker_secondary[key].id
      client_group = aws_security_group.reports_storage_client[key].id
      target_group = aws_lb_target_group.broker[key].arn
    }
  }
}
