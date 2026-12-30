resource "aws_db_subnet_group" "this" {
  name       = var.name
  subnet_ids = var.private_subnet_ids
  tags       = var.tags
}

resource "aws_security_group" "this" {
  name        = var.name
  description = "Verified PostgreSQL TLS from authorized application groups"
  vpc_id      = var.vpc_id
  tags        = var.tags
}

resource "aws_vpc_security_group_ingress_rule" "application" {
  for_each                     = var.application_security_group_ids
  security_group_id            = aws_security_group.this.id
  referenced_security_group_id = each.value
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_vpc_security_group_egress_rule" "application" {
  for_each                     = var.application_security_group_ids
  security_group_id            = each.value
  referenced_security_group_id = aws_security_group.this.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_db_parameter_group" "this" {
  name   = var.name
  family = "postgres16"

  parameter {
    name         = "rds.force_ssl"
    value        = "1"
    apply_method = "pending-reboot"
  }
  parameter {
    name         = "password_encryption"
    value        = "scram-sha-256"
    apply_method = "immediate"
  }
  tags = var.tags
}

resource "aws_db_instance" "this" {
  identifier                  = var.name
  engine                      = "postgres"
  engine_version              = var.config.engine_version
  instance_class              = var.config.instance_class
  allocated_storage           = var.config.storage_gib
  storage_type                = "gp3"
  storage_encrypted           = true
  username                    = "huellamap_db_admin"
  manage_master_user_password = true
  port                        = 5432
  db_subnet_group_name        = aws_db_subnet_group.this.name
  vpc_security_group_ids      = [aws_security_group.this.id]
  parameter_group_name        = aws_db_parameter_group.this.name
  publicly_accessible         = false
  multi_az                    = var.config.multi_az
  backup_retention_period     = var.config.backup_retention_days
  copy_tags_to_snapshot       = true
  deletion_protection         = var.config.deletion_protection
  snapshot_identifier         = var.config.snapshot_identifier
  skip_final_snapshot         = var.config.disposable
  final_snapshot_identifier   = "${var.name}-${var.config.final_snapshot_suffix}"
  allow_major_version_upgrade = false
  auto_minor_version_upgrade  = true
  apply_immediately           = false
  tags                        = var.tags

  lifecycle {
    ignore_changes = [snapshot_identifier]
  }
}

# prevent_destroy cannot depend on a variable, so this resource carries it: any plan that deletes or replaces the
# instance of a permanent environment also deletes or replaces this one, and fails.
resource "terraform_data" "protected" {
  count            = var.config.disposable ? 0 : 1
  triggers_replace = aws_db_instance.this.resource_id

  lifecycle {
    prevent_destroy = true
  }
}

output "address" {
  description = "RDS DNS hostname for verify-full clients."
  value       = aws_db_instance.this.address
}

output "admin_secret_arn" {
  description = "Administrative secret reference for the provisioning operator only."
  value       = one(aws_db_instance.this.master_user_secret[*].secret_arn)
}
output "security_group_id" {
  description = "Private RDS security group for service-specific PostgreSQL access rules."
  value       = aws_security_group.this.id
}
