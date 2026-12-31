mock_provider "aws" {
  override_during = plan

  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b"] }
  }

  mock_data "aws_caller_identity" {
    defaults = { account_id = "222222222222" }
  }
}

variables {
  environment          = "qa"
  expected_account_id  = "222222222222"
  vpc_cidr             = "10.30.0.0/16"
  public_subnet_cidrs  = ["10.30.0.0/24", "10.30.1.0/24"]
  private_subnet_cidrs = ["10.30.2.0/24", "10.30.3.0/24"]
}

run "disabled_by_default" {
  command = plan

  assert {
    condition     = output.grafana_tunnel == null && length(aws_ssm_document.grafana_tunnel) == 0
    error_message = "Default QA must not create an observability tunnel."
  }
}

run "rejects_missing_qa_host" {
  command = plan

  variables {
    observability = true
  }

  expect_failures = [terraform_data.observability_guard]
}

run "rejects_prod_even_if_enabled" {
  command = plan

  variables {
    environment   = "prod"
    observability = true
  }

  expect_failures = [terraform_data.observability_guard]
}

run "forwards_only_grafana_on_the_qa_host" {
  command = plan

  variables {
    observability = true
    postgres_rds = {
      engine_version = "16.16"
      instance_class = "db.t4g.micro"
    }
    data_host = {
      private_ip            = "10.30.0.50"
      ami_id                = "ami-0123456789abcdef0"
      instance_profile_name = "ObservabilityFixtureProfile"
      rds_ca_sha256         = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    }
  }

  assert {
    condition = (
      aws_ssm_document.grafana_tunnel[0].document_type == "Session" &&
      jsondecode(aws_ssm_document.grafana_tunnel[0].content).properties.host == "127.0.0.1" &&
      jsondecode(aws_ssm_document.grafana_tunnel[0].content).properties.portNumber == "3000" &&
      !can(jsondecode(aws_ssm_document.grafana_tunnel[0].content).parameters)
    )
    error_message = "The QA session must forward only to Grafana's loopback port."
  }
}
