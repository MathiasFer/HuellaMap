mock_provider "aws" {
  override_during = plan

  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }

  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b"] }
  }

  mock_data "aws_caller_identity" {
    defaults = { account_id = "222222222222" }
  }

  mock_data "aws_subnet" {
    defaults = { cidr_block = "10.30.0.0/24", availability_zone = "us-east-1a" }
  }

  mock_resource "aws_security_group" {
    defaults = { id = "sg-0123456789abcdef0" }
  }

  mock_resource "aws_db_instance" {
    defaults = { address = "huellamap-prod-postgres.example.us-east-1.rds.amazonaws.com" }
  }
}

variables {
  academy_lab_role     = true
  environment          = "prod"
  expected_account_id  = "222222222222"
  vpc_cidr             = "10.30.0.0/16"
  public_subnet_cidrs  = ["10.30.0.0/24", "10.30.1.0/24"]
  private_subnet_cidrs = ["10.30.2.0/24", "10.30.3.0/24"]

  postgres_rds = {
    engine_version = "16.16"
    instance_class = "db.t4g.micro"
  }

  data_host = {
    private_ip            = "10.30.0.10"
    ami_id                = "ami-0123456789abcdef0"
    instance_profile_name = "LabInstanceProfile"
    rds_ca_sha256         = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
  }
}

run "data_host" {
  command = plan

  assert {
    condition     = output.data_host.kafka_bootstrap == "10.30.0.10:9094" && !contains(var.data_ports, 9092)
    error_message = "Clients must use the TLS listener."
  }
}

run "address_outside_the_subnet" {
  command = plan

  variables {
    data_host = {
      private_ip            = "10.30.1.10"
      ami_id                = "ami-0123456789abcdef0"
      instance_profile_name = "LabInstanceProfile"
      rds_ca_sha256         = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
    }
  }

  expect_failures = [terraform_data.data_host_guard]
}

run "events_need_every_part_they_use" {
  command = plan

  variables {
    events = { outbox = true, search_consumer = true }
  }

  expect_failures = [terraform_data.events_guard]
}

run "qa_and_prod_follow_the_same_lab_role_rule" {
  command = plan

  variables {
    environment      = "qa"
    academy_lab_role = false
  }

  expect_failures = [terraform_data.academy_guard]
}
