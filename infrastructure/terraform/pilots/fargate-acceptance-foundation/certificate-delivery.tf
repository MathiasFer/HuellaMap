variable "enable_certificate_delivery" {
  description = "Create the isolated encrypted certificate share by explicit opt-in."
  type        = bool
  default     = false
}

locals {
  certificate_delivery = var.enable_certificate_delivery ? local.redundant_broker : {}
}

resource "aws_efs_file_system" "certificates" {
  for_each  = local.certificate_delivery
  encrypted = true
  tags      = { Name = "${local.name}-certificate-delivery", Temporary = "true" }
}

resource "aws_efs_access_point" "certificates" {
  for_each       = local.certificate_delivery
  file_system_id = aws_efs_file_system.certificates[each.key].id
  posix_user {
    gid = 10001
    uid = 10001
  }
  root_directory {
    path = "/reports-storage-identity"
    creation_info {
      owner_gid   = 10001
      owner_uid   = 10001
      permissions = "0700"
    }
  }
}

resource "aws_efs_file_system_policy" "certificates" {
  for_each                           = local.certificate_delivery
  file_system_id                     = aws_efs_file_system.certificates[each.key].id
  bypass_policy_lockout_safety_check = false
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Deny", Principal = "*", Action = "elasticfilesystem:Client*"
        Resource  = aws_efs_file_system.certificates[each.key].arn
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
      {
        Effect    = "Deny", Principal = "*", Action = "elasticfilesystem:Client*"
        Resource  = aws_efs_file_system.certificates[each.key].arn
        Condition = { StringNotEquals = { "elasticfilesystem:AccessPointArn" = aws_efs_access_point.certificates[each.key].arn } }
      },
      {
        Effect   = "Allow", Principal = "*", Action = "elasticfilesystem:ClientMount"
        Resource = aws_efs_file_system.certificates[each.key].arn
      },
      {
        Effect   = "Allow", Principal = { AWS = "arn:aws:iam::485209667102:role/LabRole" }
        Action   = ["elasticfilesystem:ClientMount", "elasticfilesystem:ClientWrite"]
        Resource = aws_efs_file_system.certificates[each.key].arn
      }
    ]
  })
}

resource "aws_security_group" "certificate_share" {
  for_each = local.certificate_delivery
  name     = "${local.name}-certificates"
  vpc_id   = local.vpc
}

locals {
  certificate_share_sources = var.enable_certificate_delivery && var.redundant_broker != null ? {
    publisher = aws_security_group.broker.id
    reports   = aws_security_group.reports_storage_client["pilot"].id
  } : {}
}

resource "aws_vpc_security_group_ingress_rule" "certificate_share" {
  for_each                     = local.certificate_share_sources
  security_group_id            = aws_security_group.certificate_share["pilot"].id
  referenced_security_group_id = each.value
  ip_protocol                  = "tcp"
  from_port                    = 2049
  to_port                      = 2049
}

resource "aws_vpc_security_group_egress_rule" "certificate_share" {
  for_each                     = local.certificate_share_sources
  security_group_id            = each.value
  referenced_security_group_id = aws_security_group.certificate_share["pilot"].id
  ip_protocol                  = "tcp"
  from_port                    = 2049
  to_port                      = 2049
}

resource "aws_efs_mount_target" "certificates" {
  for_each = var.enable_certificate_delivery && var.redundant_broker != null ? {
    primary   = data.aws_subnet.broker_primary["pilot"].id
    secondary = data.aws_subnet.broker_secondary["pilot"].id
  } : {}
  file_system_id  = aws_efs_file_system.certificates["pilot"].id
  subnet_id       = each.value
  security_groups = [aws_security_group.certificate_share["pilot"].id]
}

output "certificate_delivery" {
  value = {
    for key, fs in aws_efs_file_system.certificates : key => {
      file_system  = fs.id
      access_point = aws_efs_access_point.certificates[key].id
    }
  }
}
