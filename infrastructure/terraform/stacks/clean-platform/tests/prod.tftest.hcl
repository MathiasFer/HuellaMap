mock_provider "aws" {
  override_during = plan

  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }

  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b"] }
  }

  mock_resource "aws_security_group" {
    defaults = { id = "sg-0123456789abcdef0" }
  }

  mock_resource "aws_db_instance" {
    defaults = { address = "huellamap-prod-postgres.example.us-east-1.rds.amazonaws.com" }
  }
}

variables {
  environment          = "prod"
  expected_account_id  = "222222222222"
  vpc_cidr             = "10.20.0.0/16"
  public_subnet_cidrs  = ["10.20.0.0/24", "10.20.1.0/24"]
  private_subnet_cidrs = ["10.20.2.0/24", "10.20.3.0/24"]
  lb_https_enabled     = true
  lb_certificate_arn   = "arn:aws:acm:us-east-1:222222222222:certificate/example"
  photo_bucket_name    = "huellamap-prod-222222222222-photos"

  identity_ecs = {
    rds_ca_sha256         = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
    hostname              = "prod.example.org"
    execution_role_arn    = "arn:aws:iam::222222222222:role/IdentityExecution"
    database_password_arn = "arn:aws:ssm:us-east-1:222222222222:parameter/huellamap/prod/identity-service/DB_PASSWORD"
  }

  postgres_rds = {
    engine_version = "16.16"
    instance_class = "db.t4g.micro"
  }

  reports_http_api = {
    issuer             = "https://prod.example.org/auth/realms/huellamap"
    origin_server_name = "prod.example.org"
  }

  reports_ecs_intermediary = {
    mode               = "intermediary"
    execution_role_arn = "arn:aws:iam::222222222222:role/ReportsExecution"
    desired_count      = 0
    intermediary = {
      origin            = "https://broker.prod.example.org:8443"
      security_group_id = "sg-1123456789abcdef0"
      renewer_image     = "222222222222.dkr.ecr.us-east-1.amazonaws.com/huellamap/reports-service@sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
      rds_ca_sha256     = "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"
    }
    environment = {
      REPORTS_DB_USER         = "reports"
      KAFKA_BOOTSTRAP_SERVERS = "127.0.0.1:1"
      OIDC_ISSUER_URI         = "https://prod.example.org/auth/realms/huellamap"
      OIDC_JWKS_URI           = "https://prod.example.org/auth/realms/huellamap/protocol/openid-connect/certs"
      N8N_ENABLED             = "false"
    }
    secrets = {
      for name in ["REPORTS_DB_PASSWORD", "BROKER_CLIENT_P12", "BROKER_STORE_PASSWORD", "BROKER_SERVER_CA", "BROKER_RENEWAL_CA"] :
      name => "arn:aws:ssm:us-east-1:222222222222:parameter/huellamap/prod/reports-service/ecs/${name}"
    }
  }

  release_images = {
    identity-service = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    reports-service  = "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    web              = "sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
  }

  web_ecs = {
    execution_role_arn = "arn:aws:iam::222222222222:role/WebExecution"
  }
}

run "fresh_prod_account" {
  command = plan

  override_data {
    target = data.aws_caller_identity.current
    values = { account_id = "222222222222" }
  }

  assert {
    condition     = aws_ecs_cluster.identity[0].name == "huellamap-prod-identity-fargate" && output.photo_bucket_name == "huellamap-prod-222222222222-photos"
    error_message = "The clean stack should use the account-scoped inputs and a dedicated cluster."
  }

  assert {
    condition     = tonumber(aws_lb_target_group.qa_identity["live"].deregistration_delay) == 300 && local.deregistration_delay == 300
    error_message = "PROD keeps the draining time of AWS."
  }

  assert {
    condition     = aws_s3_bucket_public_access_block.report_photos[0].block_public_policy && module.reports_http_api[0].target_group_arn == null
    error_message = "The clean photos bucket must block public access."
  }

  assert {
    condition     = aws_ecs_task_definition.web["live"].task_role_arn == null
    error_message = "The web must not receive AWS credentials."
  }
}

run "prod_rejects_lab_role_without_the_academy_decision" {
  command = plan

  variables {
    identity_ecs = {
      rds_ca_sha256         = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
      hostname              = "prod.example.org"
      execution_role_arn    = "arn:aws:iam::222222222222:role/LabRole"
      database_password_arn = "arn:aws:ssm:us-east-1:222222222222:parameter/huellamap/prod/identity-service/DB_PASSWORD"
    }
  }

  override_data {
    target = data.aws_caller_identity.current
    values = { account_id = "222222222222" }
  }

  expect_failures = [terraform_data.academy_guard]
}
