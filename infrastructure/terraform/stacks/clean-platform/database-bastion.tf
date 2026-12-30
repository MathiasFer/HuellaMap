variable "database_bastion" {
  description = "Opt-in private QA PostgreSQL Session Manager host."
  type = object({
    ami_id                = string
    instance_profile_name = string
  })
  default = null
  validation {
    condition = var.database_bastion == null ? true : (
      can(regex("^ami-[a-f0-9]+$", var.database_bastion.ami_id)) &&
      can(regex("^[A-Za-z0-9+=,.@_-]+$", var.database_bastion.instance_profile_name)) &&
      lower(var.database_bastion.instance_profile_name) != "labinstanceprofile"
    )
    error_message = "Supply a pinned SSM-ready AMI and an existing scoped instance profile."
  }
}

locals {
  database_bastion_enabled = var.database_bastion != null
  database_bastion_name    = format("%s-%s-db-bastion", var.project_name, var.environment)
  bastion_tags             = merge(var.extra_tags, { Environment = var.environment, Name = local.database_bastion_name })
}

resource "aws_security_group" "database_bastion" {
  count       = local.database_bastion_enabled ? 1 : 0
  name        = local.database_bastion_name
  description = "Private database tunnel with no inbound access"
  vpc_id      = local.network.vpc_id
  tags        = local.bastion_tags

  lifecycle {
    precondition {
      condition     = var.environment == "qa" && var.postgres_rds != null
      error_message = "The database bastion requires private RDS and is restricted to QA."
    }
  }
}

resource "aws_security_group" "database_bastion_endpoints" {
  count       = local.database_bastion_enabled ? 1 : 0
  name        = format("%s-ssm", local.database_bastion_name)
  description = "Session Manager API access from the database bastion"
  vpc_id      = local.network.vpc_id
  tags        = local.bastion_tags
}

resource "aws_vpc_security_group_egress_rule" "database_bastion_to_ssm" {
  count                        = local.database_bastion_enabled ? 1 : 0
  security_group_id            = aws_security_group.database_bastion[0].id
  referenced_security_group_id = aws_security_group.database_bastion_endpoints[0].id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}

resource "aws_vpc_security_group_ingress_rule" "database_bastion_endpoints" {
  count                        = local.database_bastion_enabled ? 1 : 0
  security_group_id            = aws_security_group.database_bastion_endpoints[0].id
  referenced_security_group_id = aws_security_group.database_bastion[0].id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}

resource "aws_vpc_endpoint" "database_bastion_ssm" {
  for_each            = local.database_bastion_enabled ? toset(["ssm", "ssmmessages"]) : toset([])
  vpc_id              = local.network.vpc_id
  service_name        = format("com.amazonaws.%s.%s", var.aws_region, each.key)
  vpc_endpoint_type   = "Interface"
  private_dns_enabled = false
  security_group_ids  = [aws_security_group.database_bastion_endpoints[0].id]
  subnet_ids          = [local.network.private_subnet_ids[0]]
  tags                = local.bastion_tags
}

resource "aws_instance" "database_bastion" {
  count                       = local.database_bastion_enabled ? 1 : 0
  ami                         = var.database_bastion.ami_id
  instance_type               = "t3.micro"
  subnet_id                   = local.network.private_subnet_ids[0]
  associate_public_ip_address = false
  iam_instance_profile        = var.database_bastion.instance_profile_name
  vpc_security_group_ids      = [aws_security_group.database_bastion[0].id]
  user_data = <<-SH
    #!/bin/bash
    set -eu
    systemctl mask --now sshd.service
    install -d -m 0755 /etc/amazon/ssm
    cat > /etc/amazon/ssm/amazon-ssm-agent.json <<'SSM'
    ${jsonencode({
  Ssm = { Endpoint = aws_vpc_endpoint.database_bastion_ssm["ssm"].dns_entry[0].dns_name }
  Mgs = { Endpoint = aws_vpc_endpoint.database_bastion_ssm["ssmmessages"].dns_entry[0].dns_name }
})}
    SSM
    systemctl enable --now amazon-ssm-agent.service
    systemctl restart amazon-ssm-agent.service
  SH
user_data_replace_on_change = true
tags                        = local.bastion_tags

metadata_options {
  http_endpoint               = "enabled"
  http_tokens                 = "required"
  http_put_response_hop_limit = 1
}

root_block_device {
  encrypted             = true
  delete_on_termination = true
  volume_type           = "gp3"
}

depends_on = [terraform_data.account_guard, aws_vpc_endpoint.database_bastion_ssm]
}

resource "aws_ssm_document" "database_bastion" {
  count           = local.database_bastion_enabled ? 1 : 0
  name            = local.database_bastion_name
  document_type   = "Session"
  document_format = "JSON"
  tags            = local.bastion_tags
  content = jsonencode({
    schemaVersion = "1.0"
    description   = "Forward only to private PostgreSQL. Use verified PostgreSQL TLS."
    sessionType   = "Port"
    inputs        = { idleSessionTimeout = "10", maxSessionDuration = "30" }
    properties = {
      type            = "LocalPortForwarding"
      host            = one(module.postgres_rds[*].address)
      portNumber      = "5432"
      localPortNumber = "15432"
    }
  })
}

output "database_bastion" {
  description = "Private QA bastion, scoped Session document and TLS hostname."
  value = local.database_bastion_enabled ? {
    instance_id = aws_instance.database_bastion[0].id
    document    = aws_ssm_document.database_bastion[0].name
    database    = one(module.postgres_rds[*].address)
  } : null
}
