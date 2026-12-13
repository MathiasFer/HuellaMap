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
variable "desired_count" {
  type    = number
  default = 0
  validation {
    condition     = contains([0, 1, 2], var.desired_count)
    error_message = "Identity pilot is restricted to zero, one or two tasks."
  }
}
variable "pilot_network" {
  type = object({
    vpc            = string
    subnets        = list(string)
    probe_group    = string
    database_group = string
    database_host  = string
    issuer_origin  = string
    rds_ca_sha256  = string
  })
  validation {
    condition = (
      var.pilot_network.probe_group != "sg-0e441456acfddb284" &&
      var.pilot_network.database_group != "sg-07c77796530ecd798" &&
      startswith(var.pilot_network.database_host, "hm36-full-acceptance.") &&
      can(regex("^https://10[.]10[.][0-9.]+:8446/auth$", var.pilot_network.issuer_origin)) &&
      can(regex("^[a-f0-9]{64}$", var.pilot_network.rds_ca_sha256))
    )
    error_message = "Use isolated pilot security groups, the dedicated RDS instance and private issuer."
  }
}
locals {
  name    = "hm36-qa-identity-storage-acceptance"
  cluster = "arn:aws:ecs:us-east-1:485209667102:cluster/huellamap-qa-identity-fargate"
}
resource "aws_security_group" "identity" {
  name        = local.name
  description = "Isolated Identity pilot"
  vpc_id      = var.pilot_network.vpc
}
resource "aws_vpc_security_group_ingress_rule" "cluster" {
  for_each                     = toset(["7800", "57800"])
  security_group_id            = aws_security_group.identity.id
  referenced_security_group_id = aws_security_group.identity.id
  ip_protocol                  = "tcp"
  from_port                    = tonumber(each.value)
  to_port                      = tonumber(each.value)
}
resource "aws_vpc_security_group_egress_rule" "cluster" {
  for_each                     = toset(["7800", "57800"])
  security_group_id            = aws_security_group.identity.id
  referenced_security_group_id = aws_security_group.identity.id
  ip_protocol                  = "tcp"
  from_port                    = tonumber(each.value)
  to_port                      = tonumber(each.value)
}
resource "aws_vpc_security_group_ingress_rule" "probe" {
  security_group_id            = aws_security_group.identity.id
  referenced_security_group_id = var.pilot_network.probe_group
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}
resource "aws_vpc_security_group_egress_rule" "probe" {
  security_group_id            = var.pilot_network.probe_group
  referenced_security_group_id = aws_security_group.identity.id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}
resource "aws_vpc_security_group_egress_rule" "https" {
  security_group_id = aws_security_group.identity.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}
resource "aws_vpc_security_group_egress_rule" "rds" {
  security_group_id            = aws_security_group.identity.id
  referenced_security_group_id = var.pilot_network.database_group
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}
resource "aws_vpc_security_group_ingress_rule" "rds" {
  security_group_id            = var.pilot_network.database_group
  referenced_security_group_id = aws_security_group.identity.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}
resource "aws_cloudwatch_log_group" "identity" {
  name              = "/ecs/${local.name}"
  retention_in_days = 1
}
resource "aws_ecs_task_definition" "identity" {
  family                   = local.name
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  execution_role_arn       = "arn:aws:iam::485209667102:role/LabRole"
  cpu                      = 512
  memory                   = 2048
  volume {
    name = "rds-ca"
  }
  container_definitions = jsonencode([
    {
      name       = "rds-ca-init"
      image      = "docker.io/library/python@sha256:f78d4aeebc7903c6a445e7480e2d765dc0f67e6d235564e66f1f556172e60612"
      essential  = false
      entryPoint = ["python", "-c"]
      command = [<<-PY
        import hashlib, pathlib, urllib.request
        with urllib.request.urlopen('https://truststore.pki.rds.amazonaws.com/us-east-1/us-east-1-bundle.pem', timeout=20) as response:
            ca=response.read(1000000)
        if hashlib.sha256(ca).hexdigest() != '${var.pilot_network.rds_ca_sha256}':
            raise SystemExit('Unexpected RDS CA fingerprint')
        p=pathlib.Path('/run/rds-ca/rds.pem')
        p.write_bytes(ca)
        p.chmod(0o644)
      PY
      ]
      mountPoints = [{ sourceVolume = "rds-ca", containerPath = "/run/rds-ca", readOnly = false }]
    },
    {
      name         = "identity"
      image        = "485209667102.dkr.ecr.us-east-1.amazonaws.com/huellamap/identity-service@sha256:8223d2afbbdeaa2c9fc0754a594b60e56193fa3da5bf550c17661537c2c5f3b6"
      essential    = true
      entryPoint   = ["/opt/keycloak/bin/kc.sh"]
      command      = ["start", "--optimized", "--import-realm"]
      dependsOn    = [{ containerName = "rds-ca-init", condition = "SUCCESS" }]
      portMappings = [{ containerPort = 8080, protocol = "tcp" }]
      mountPoints  = [{ sourceVolume = "rds-ca", containerPath = "/run/rds-ca", readOnly = true }]
      environment = [for key, value in {
        KC_DB_URL                 = "jdbc:postgresql://${var.pilot_network.database_host}:5432/identity_storage_pilot?sslmode=verify-full&sslrootcert=/run/rds-ca/rds.pem&connectTimeout=5"
        KC_DB_USERNAME            = "identity_storage_pilot"
        KC_HOSTNAME               = var.pilot_network.issuer_origin
        KC_HOSTNAME_STRICT        = "true"
        KC_HTTP_ENABLED           = "true"
        KC_PROXY_HEADERS          = "xforwarded"
        KC_CACHE                  = "ispn"
        KC_CACHE_STACK            = "jdbc-ping"
        KC_DB_POOL_MAX_SIZE       = "8"
        AWS_EC2_METADATA_DISABLED = "true"
      } : { name = key, value = value }]
      secrets = [{
        name      = "KC_DB_PASSWORD"
        valueFrom = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/hm36-storage-sdk-pilot/IDENTITY_DB_PASSWORD"
      }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.identity.name
          awslogs-region        = "us-east-1"
          awslogs-stream-prefix = "isolated"
        }
      }
    },
  ])
}
resource "aws_ecs_service" "identity" {
  name                   = local.name
  cluster                = local.cluster
  task_definition        = aws_ecs_task_definition.identity.arn
  launch_type            = "FARGATE"
  desired_count          = var.desired_count
  enable_execute_command = false
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  network_configuration {
    subnets          = var.pilot_network.subnets
    security_groups  = [aws_security_group.identity.id]
    assign_public_ip = true
  }
  depends_on = [aws_vpc_security_group_ingress_rule.rds]
}
