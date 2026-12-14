mock_provider "aws" {
  override_during = plan

  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }

  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b"] }
  }

  mock_data "aws_caller_identity" {
    defaults = { account_id = "111111111111" }
  }
}

run "certificate_covers_every_host_name" {
  command = plan

  # Only the certificate: the rest of the stack has its own tests.
  plan_options {
    target = [aws_acm_certificate.public]
  }

  variables {
    environment          = "qa"
    expected_account_id  = "111111111111"
    vpc_cidr             = "10.20.0.0/16"
    public_subnet_cidrs  = ["10.20.0.0/24", "10.20.1.0/24"]
    private_subnet_cidrs = ["10.20.2.0/24", "10.20.3.0/24"]
    certificate_domains  = ["qa.example.org", "broker.qa.example.org"]
  }

  assert {
    condition = (
      aws_acm_certificate.public[0].domain_name == "qa.example.org" &&
      aws_acm_certificate.public[0].subject_alternative_names == toset(["broker.qa.example.org"]) &&
      aws_acm_certificate.public[0].validation_method == "DNS"
    )
    error_message = "The certificate must include every configured host name and use DNS validation."
  }
}
