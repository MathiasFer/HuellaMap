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
    defaults = {
      address            = "huellamap-qa-postgres.example.us-east-1.rds.amazonaws.com"
      master_user_secret = [{ secret_arn = "arn:aws:secretsmanager:us-east-1:222222222222:secret:admin" }]
    }
  }
}

variables {
  environment          = "qa"
  expected_account_id  = "222222222222"
  vpc_cidr             = "10.30.0.0/16"
  public_subnet_cidrs  = ["10.30.0.0/24", "10.30.1.0/24"]
  private_subnet_cidrs = ["10.30.2.0/24", "10.30.3.0/24"]

  postgres_rds = {
    engine_version = "16.16"
    instance_class = "db.t4g.micro"
  }
}


run "disabled_by_default" {
  command = plan
  override_data {
    target = data.aws_caller_identity.current
    values = { account_id = "222222222222" }
  }
  assert {
    condition     = output.database_bastion == null && length(aws_instance.database_bastion) == 0
    error_message = "The database bastion must be opt-in."
  }
}

run "private_database_tunnel" {
  command = plan
  variables {
    database_bastion = {
      ami_id                = "ami-0123456789abcdef0"
      instance_profile_name = "DatabaseSessionManager"
    }
  }
  override_data {
    target = data.aws_caller_identity.current
    values = { account_id = "222222222222" }
  }
  assert {
    condition = (
      !aws_instance.database_bastion[0].associate_public_ip_address &&
      aws_instance.database_bastion[0].metadata_options[0].http_tokens == "required" &&
      aws_instance.database_bastion[0].root_block_device[0].encrypted &&
      length(aws_security_group.database_bastion[0].ingress) == 0 &&
      alltrue([for endpoint in aws_vpc_endpoint.database_bastion_ssm : !endpoint.private_dns_enabled])
    )
    error_message = "The host must be private, encrypted, IMDSv2-only, and isolated from unrelated SSM clients."
  }
  assert {
    condition = (
      jsondecode(aws_ssm_document.database_bastion[0].content).properties.host == "huellamap-qa-postgres.example.us-east-1.rds.amazonaws.com" &&
      jsondecode(aws_ssm_document.database_bastion[0].content).properties.portNumber == "5432" &&
      !can(jsondecode(aws_ssm_document.database_bastion[0].content).parameters)
    )
    error_message = "The session must pin PostgreSQL without caller-controlled parameters."
  }
}

run "reject_prod" {
  command = plan
  variables {
    environment      = "prod"
    database_bastion = { ami_id = "ami-0123456789abcdef0", instance_profile_name = "DatabaseSessionManager" }
  }
  override_data {
    target = data.aws_caller_identity.current
    values = { account_id = "222222222222" }
  }
  expect_failures = [aws_security_group.database_bastion]
}

run "reject_shared_lab_instance_profile" {
  command = plan
  variables {
    database_bastion = { ami_id = "ami-0123456789abcdef0", instance_profile_name = "LabInstanceProfile" }
  }
  override_data {
    target = data.aws_caller_identity.current
    values = { account_id = "222222222222" }
  }
  expect_failures = [var.database_bastion]
}
