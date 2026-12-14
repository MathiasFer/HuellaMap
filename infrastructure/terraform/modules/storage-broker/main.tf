locals {
  subnets = {
    primary   = var.subnet_ids[0]
    secondary = var.subnet_ids[1]
  }
  bucket_arn    = "arn:${var.partition}:s3:::${var.bucket_name}"
  parameter_arn = "arn:${var.partition}:ssm:${var.region}:${var.account_id}:parameter${var.certificate_parameter_prefix}"
  reports_secret_prefix = coalesce(
    var.reports_secret_parameter_prefix,
    "${var.certificate_parameter_prefix}/reports",
  )
  reports_parameter_arn = "arn:${var.partition}:ssm:${var.region}:${var.account_id}:parameter${local.reports_secret_prefix}"
  broker_files = [
    "certificate_bootstrap.py",
    "client_certificate.py",
    "credential_agent.py",
    "hm36-storage-broker.service",
    "hm36-storage-credentials.service",
    "hm36-storage-issuer.service",
    "hm36-storage-renew.service",
    "hm36-storage-renew.timer",
    "renew_server_certificate.py",
    "renewal_client.py",
    "renewal_issuer.py",
    "renew_task_identity.py",
    "server.py",
    "storage_scope.py",
    "verify_boundary.py",
  ]
  broker_payload = base64gzip(jsonencode({
    for name in local.broker_files : name => replace(
      file("${path.module}/../../../../infrastructure/storage-broker/${name}"), "\r\n", "\n"
    )
  }))
}

data "aws_subnet" "selected" {
  for_each = local.subnets
  id       = each.value
}

resource "terraform_data" "guard" {
  lifecycle {
    precondition {
      condition = (
        data.aws_subnet.selected["primary"].vpc_id == var.vpc_id &&
        data.aws_subnet.selected["secondary"].vpc_id == var.vpc_id &&
        data.aws_subnet.selected["primary"].availability_zone_id != data.aws_subnet.selected["secondary"].availability_zone_id
      )
      error_message = "The two broker subnets must belong to the configured VPC and distinct Availability Zones."
    }
  }
}

resource "aws_security_group" "nlb" {
  name        = "${var.name}-nlb"
  description = "Private storage broker NLB"
  vpc_id      = var.vpc_id
  tags        = merge(var.tags, { Name = "${var.name}-nlb" })

  depends_on = [terraform_data.guard]
}

resource "aws_vpc_security_group_ingress_rule" "nlb_client" {
  for_each = var.client_security_group_id == null ? {} : { reports = var.client_security_group_id }

  security_group_id            = aws_security_group.nlb.id
  referenced_security_group_id = each.value
  ip_protocol                  = "tcp"
  from_port                    = 8443
  to_port                      = 8443
}

resource "aws_security_group" "host" {
  name        = "${var.name}-host"
  description = "Private storage broker hosts"
  vpc_id      = var.vpc_id
  tags        = merge(var.tags, { Name = "${var.name}-host" })

  depends_on = [terraform_data.guard]
}

resource "aws_vpc_security_group_egress_rule" "nlb_host" {
  security_group_id            = aws_security_group.nlb.id
  referenced_security_group_id = aws_security_group.host.id
  ip_protocol                  = "tcp"
  from_port                    = 8443
  to_port                      = 8443
}

resource "aws_vpc_security_group_ingress_rule" "host_nlb" {
  security_group_id            = aws_security_group.host.id
  referenced_security_group_id = aws_security_group.nlb.id
  ip_protocol                  = "tcp"
  from_port                    = 8443
  to_port                      = 8443
}

resource "aws_vpc_security_group_egress_rule" "host_https" {
  security_group_id = aws_security_group.host.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_egress_rule" "host_dns_tcp" {
  security_group_id = aws_security_group.host.id
  cidr_ipv4         = var.vpc_cidr
  ip_protocol       = "tcp"
  from_port         = 53
  to_port           = 53
}

resource "aws_vpc_security_group_egress_rule" "host_dns_udp" {
  security_group_id = aws_security_group.host.id
  cidr_ipv4         = var.vpc_cidr
  ip_protocol       = "udp"
  from_port         = 53
  to_port           = 53
}

resource "aws_vpc_security_group_egress_rule" "host_imds" {
  security_group_id = aws_security_group.host.id
  cidr_ipv4         = "169.254.169.254/32"
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
}

resource "aws_vpc_security_group_egress_rule" "host_ntp" {
  security_group_id = aws_security_group.host.id
  cidr_ipv4         = "169.254.169.123/32"
  ip_protocol       = "udp"
  from_port         = 123
  to_port           = 123
}

data "aws_iam_policy_document" "broker" {
  statement {
    sid       = "PhotoPrefixObjects"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${local.bucket_arn}/${var.object_prefix}*"]
  }

  statement {
    sid       = "BrokerCertificateParameters"
    effect    = "Allow"
    actions   = ["ssm:GetParameter", "ssm:GetParameters", "ssm:PutParameter"]
    resources = distinct(["${local.parameter_arn}/*", "${local.reports_parameter_arn}/*"])
  }

  statement {
    sid       = "UseSsmEncryptionKey"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey"]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${var.region}.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "broker" {
  name        = "${var.name}-host"
  description = "Storage broker host identity scoped to the photo prefix and certificate parameters"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
  tags = var.tags
}

resource "aws_iam_role_policy" "broker" {
  name   = "${var.name}-boundary"
  role   = aws_iam_role.broker.id
  policy = data.aws_iam_policy_document.broker.json
}

resource "aws_iam_instance_profile" "broker" {
  name = "${var.name}-host"
  role = aws_iam_role.broker.name
  tags = var.tags
}

resource "aws_lb" "this" {
  name                             = var.name
  internal                         = true
  load_balancer_type               = "network"
  enable_cross_zone_load_balancing = true
  security_groups                  = [aws_security_group.nlb.id]
  subnets                          = values(local.subnets)
  tags                             = merge(var.tags, { Name = var.name })

  depends_on = [terraform_data.guard]
}

resource "aws_lb_target_group" "this" {
  name        = var.name
  vpc_id      = var.vpc_id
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

  tags = var.tags
}

resource "aws_lb_listener" "this" {
  load_balancer_arn = aws_lb.this.arn
  port              = 8443
  protocol          = "TCP"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.this.arn
  }

  tags = var.tags
}

resource "aws_lb_target_group_attachment" "this" {
  for_each         = aws_instance.this
  target_group_arn = aws_lb_target_group.this.arn
  target_id        = each.value.id
}

resource "aws_instance" "this" {
  for_each = local.subnets

  ami                         = var.ami_id
  instance_type               = var.instance_type
  subnet_id                   = each.value
  associate_public_ip_address = var.associate_public_ip_address
  vpc_security_group_ids      = [aws_security_group.host.id]
  iam_instance_profile        = aws_iam_instance_profile.broker.name
  user_data_base64            = local.user_data[each.key]
  user_data_replace_on_change = true
  monitoring                  = false

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  root_block_device {
    volume_size           = var.root_volume_size
    volume_type           = "gp3"
    encrypted             = true
    delete_on_termination = true
  }

  tags = merge(var.tags, { Name = "${var.name}-${each.key}" })

  depends_on = [terraform_data.guard, aws_iam_instance_profile.broker]
}

locals {
  user_data_rendered = {
    for key, subnet in local.subnets : key => templatefile("${path.module}/templates/user-data.sh.tftpl", {
      payload               = local.broker_payload
      role                  = key
      region                = var.region
      bucket_name           = var.bucket_name
      object_prefix         = var.object_prefix
      certificate_prefix    = var.certificate_parameter_prefix
      reports_secret_prefix = local.reports_secret_prefix
      dns_name              = aws_lb.this.dns_name
    })
  }
  user_data = {
    for key, rendered in local.user_data_rendered : key => (
      length(base64encode(rendered)) > 21844 ? base64gzip(rendered) : base64encode(rendered)
    )
  }
}
