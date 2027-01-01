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
    defaults = { address = "huellamap-qa-postgres.example.us-east-1.rds.amazonaws.com" }
  }

  mock_resource "aws_lb" {
    defaults = {
      arn      = "arn:aws:elasticloadbalancing:us-east-1:111111111111:loadbalancer/app/huellamap-qa/0123456789abcdef"
      dns_name = "internal-huellamap-qa-storage-broker.example"
    }
  }
}

variables {
  environment          = "qa"
  expected_account_id  = "111111111111"
  vpc_cidr             = "10.20.0.0/16"
  public_subnet_cidrs  = ["10.20.0.0/24", "10.20.1.0/24"]
  private_subnet_cidrs = ["10.20.2.0/24", "10.20.3.0/24"]
  lb_https_enabled     = true
  lb_certificate_arn   = "arn:aws:acm:us-east-1:111111111111:certificate/example"
  photo_bucket_name    = "huellamap-qa-111111111111-photos"

  identity_ecs = {
    rds_ca_sha256         = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
    hostname              = "qa.example.org"
    execution_role_arn    = "arn:aws:iam::111111111111:role/IdentityExecution"
    database_password_arn = "arn:aws:ssm:us-east-1:111111111111:parameter/huellamap/qa/identity-service/DB_PASSWORD"
  }

  postgres_rds = {
    engine_version = "16.16"
    instance_class = "db.t4g.micro"
  }

  reports_http_api = {
    issuer             = "https://qa.example.org/auth/realms/huellamap"
    origin_server_name = "qa.example.org"
  }

  reports_ecs_intermediary = {
    mode               = "intermediary"
    execution_role_arn = "arn:aws:iam::111111111111:role/ReportsExecution"
    desired_count      = 0
    intermediary = {
      origin            = "https://broker.qa.example.org:8443"
      security_group_id = "sg-1123456789abcdef0"
      renewer_image     = "111111111111.dkr.ecr.us-east-1.amazonaws.com/huellamap/reports-service@sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
      rds_ca_sha256     = "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"
    }
    environment = {
      REPORTS_DB_USER         = "reports"
      KAFKA_BOOTSTRAP_SERVERS = "127.0.0.1:1"
      OIDC_ISSUER_URI         = "https://qa.example.org/auth/realms/huellamap"
      OIDC_JWKS_URI           = "https://qa.example.org/auth/realms/huellamap/protocol/openid-connect/certs"
      N8N_ENABLED             = "false"
    }
    secrets = {
      for name in ["REPORTS_DB_PASSWORD", "BROKER_CLIENT_P12", "BROKER_STORE_PASSWORD", "BROKER_SERVER_CA", "BROKER_RENEWAL_CA"] :
      name => "arn:aws:ssm:us-east-1:111111111111:parameter/huellamap/qa/reports-service/ecs/${name}"
    }
  }

  release_images = {
    identity-service = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    reports-service  = "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
}

run "fresh_qa_account" {
  command = plan

  override_data {
    target = data.aws_caller_identity.current
    values = { account_id = "111111111111" }
  }

  assert {
    condition     = aws_ecs_task_definition.realm["live"].task_role_arn == null && output.realm_task.account == "111111111111"
    error_message = "The realm task must not receive AWS credentials."
  }

  assert {
    condition     = aws_ecs_cluster.identity[0].name == "huellamap-qa-identity-fargate" && output.photo_bucket_name == "huellamap-qa-111111111111-photos"
    error_message = "The clean stack should use the account-scoped inputs and a dedicated cluster."
  }

  assert {
    condition     = tonumber(aws_lb_target_group.qa_identity["live"].deregistration_delay) == 30 && local.deregistration_delay == 30
    error_message = "A teardown of QA must not wait 5 minutes for idle connections."
  }

  assert {
    condition     = aws_s3_bucket_public_access_block.report_photos[0].block_public_policy && module.reports_http_api[0].target_group_arn == null
    error_message = "The clean photos bucket must block public access."
  }
}

run "storage_broker_feeds_reports_intermediary" {
  command = plan

  override_data {
    target = data.aws_caller_identity.current
    values = { account_id = "111111111111" }
  }

  override_data {
    target = module.storage_broker[0].data.aws_subnet.selected["primary"]
    values = {
      vpc_id               = "vpc-0123456789abcdef0"
      availability_zone_id = "use1-az1"
      cidr_block           = "10.20.0.0/24"
    }
  }

  override_data {
    target = module.storage_broker[0].data.aws_subnet.selected["secondary"]
    values = {
      vpc_id               = "vpc-0123456789abcdef0"
      availability_zone_id = "use1-az2"
      cidr_block           = "10.20.1.0/24"
    }
  }

  override_resource {
    target          = module.storage_broker[0].aws_security_group.nlb
    values          = { id = "sg-1123456789abcdef0" }
    override_during = plan
  }

  variables {
    storage_broker = {
      ami_id                = "ami-0123456789abcdef0"
      instance_profile_name = "BrokerHost"
      role_name             = "BrokerHost"
      renewer_image         = "111111111111.dkr.ecr.us-east-1.amazonaws.com/huellamap/renewal@sha256:eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
    }
    reports_ecs_intermediary = {
      mode               = "intermediary"
      execution_role_arn = "arn:aws:iam::111111111111:role/ReportsExecution"
      desired_count      = 0
      intermediary = {
        rds_ca_sha256 = "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"
      }
      environment = {
        REPORTS_DB_USER         = "reports"
        KAFKA_BOOTSTRAP_SERVERS = "127.0.0.1:1"
        OIDC_ISSUER_URI         = "https://qa.example.org/auth/realms/huellamap"
        OIDC_JWKS_URI           = "https://qa.example.org/auth/realms/huellamap/protocol/openid-connect/certs"
        N8N_ENABLED             = "false"
      }
      secrets = {
        REPORTS_DB_PASSWORD = "arn:aws:ssm:us-east-1:111111111111:parameter/huellamap/qa/reports-service/ecs/REPORTS_DB_PASSWORD"
      }
    }
  }

  assert {
    condition = (
      length(module.storage_broker) == 1 &&
      module.storage_broker[0].security_group_id != null &&
      can(regex("^https://.+\\.example:8443$", module.storage_broker[0].origin)) &&
      length(module.storage_broker[0].reports_secrets) == 4
    )
    error_message = "Enabling storage_broker must expose the NLB origin and Reports secret ARNs."
  }

  assert {
    condition     = output.storage_broker_origin == module.storage_broker[0].origin && length(output.storage_broker_reports_secrets) == 4
    error_message = "The clean stack must expose the broker origin and secret ARNs."
  }
}
