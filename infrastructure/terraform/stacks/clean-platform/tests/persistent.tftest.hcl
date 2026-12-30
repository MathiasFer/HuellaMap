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
  # The network, registry, certificate and data volume come from the clean-persistent stack.
  persistent = {
    vpc_id             = "vpc-0aaaaaaaaaaaaaaaa"
    public_subnet_ids  = ["subnet-0aaaaaaaaaaaaaaa1", "subnet-0aaaaaaaaaaaaaaa2"]
    private_subnet_ids = ["subnet-0aaaaaaaaaaaaaaa3", "subnet-0aaaaaaaaaaaaaaa4"]
    data_volume_id     = "vol-0aaaaaaaaaaaaaaaa"
    ecr_repository_urls = {
      for name in ["identity-service", "reports-service", "search-service", "analytics-service", "web"] :
      name => "111111111111.dkr.ecr.us-east-1.amazonaws.com/huellamap/${name}"
    }
  }
  lb_https_enabled   = true
  lb_certificate_arn = "arn:aws:acm:us-east-1:111111111111:certificate/example"
  photo_bucket_name  = "huellamap-qa-111111111111-photos"

  identity_ecs = {
    rds_ca_sha256         = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
    hostname              = "qa.example.org"
    execution_role_arn    = "arn:aws:iam::111111111111:role/IdentityExecution"
    database_password_arn = "arn:aws:ssm:us-east-1:111111111111:parameter/huellamap/qa/identity-service/DB_PASSWORD"
  }

  postgres_rds = {
    engine_version = "16.16"
    instance_class = "db.t4g.micro"
    disposable     = true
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

run "a_disposable_stack_owns_nothing_persistent" {
  command = plan
  override_data {
    target = data.aws_caller_identity.current
    values = { account_id = "111111111111" }
  }

  assert {
    condition = (
      length(module.networking) == 0 && length(module.ecr) == 0 && length(aws_acm_certificate.public) == 0 &&
      length(aws_s3_bucket_public_access_block.report_photos) == 0 && length(aws_s3_bucket_policy.report_photos) == 0
    )
    error_message = "The persistent resources must belong only to the clean-persistent stack."
  }
}

run "a_second_certificate_is_rejected" {
  command = plan
  override_data {
    target = data.aws_caller_identity.current
    values = { account_id = "111111111111" }
  }

  variables {
    certificate_domains = ["qa.example.org"]
  }
  expect_failures = [terraform_data.persistent_guard]
}
