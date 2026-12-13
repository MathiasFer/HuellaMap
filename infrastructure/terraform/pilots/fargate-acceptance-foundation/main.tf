terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
}
provider "aws" {
  profile             = "huellamap-qa"
  region              = "us-east-1"
  allowed_account_ids = ["485209667102"]
}
locals {
  vpc  = "vpc-05eb98a82086ad145"
  name = "hm36-full-acceptance"
}
resource "aws_security_group" "broker" {
  name   = "${local.name}-broker"
  vpc_id = local.vpc
}
resource "aws_security_group" "database" {
  name   = "${local.name}-db"
  vpc_id = local.vpc
}
resource "aws_vpc_security_group_egress_rule" "broker_https" {
  security_group_id = aws_security_group.broker.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}
resource "aws_vpc_security_group_egress_rule" "broker_db" {
  security_group_id            = aws_security_group.broker.id
  referenced_security_group_id = aws_security_group.database.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}
resource "aws_vpc_security_group_ingress_rule" "database" {
  security_group_id            = aws_security_group.database.id
  referenced_security_group_id = aws_security_group.broker.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}
resource "aws_db_instance" "pilot" {
  identifier                  = local.name
  engine                      = "postgres"
  engine_version              = "16.16"
  instance_class              = "db.t4g.micro"
  allocated_storage           = 20
  storage_type                = "gp3"
  storage_encrypted           = true
  username                    = "pilotadmin"
  manage_master_user_password = true
  db_subnet_group_name        = "huellamap-qa-postgres"
  vpc_security_group_ids      = [aws_security_group.database.id]
  publicly_accessible         = false
  backup_retention_period     = 0
  skip_final_snapshot         = true
  deletion_protection         = false
  apply_immediately           = true
  tags                        = { Purpose = local.name, Temporary = "true" }
}
resource "aws_instance" "broker" {
  ami                         = "ami-000d209a4fc9822c4"
  instance_type               = "t3.medium"
  subnet_id                   = "subnet-0f75f51966dcdda2a"
  associate_public_ip_address = true
  vpc_security_group_ids      = [aws_security_group.broker.id]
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
  tags = { Name = local.name, Purpose = local.name, Temporary = "true" }
}
resource "aws_ecr_repository" "reports" {
  name                 = "hm36-storage-reports-pilot-full"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = true
}
output "pilot" {
  value = {
    broker         = aws_instance.broker.id
    broker_ip      = aws_instance.broker.private_ip
    broker_group   = aws_security_group.broker.id
    database_group = aws_security_group.database.id
    rds            = aws_db_instance.pilot.address
    ecr            = aws_ecr_repository.reports.repository_url
  }
}
