mock_provider "aws" {
  override_during = plan

  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }

  mock_data "aws_subnet" {
    defaults = {
      vpc_id               = "vpc-00000000000000001"
      availability_zone_id = "use1-az1"
      cidr_block           = "10.10.0.0/20"
    }
  }

  mock_resource "aws_security_group" {
    defaults = {
      id = "sg-00000000000000001"
    }
  }

  mock_resource "aws_lb" {
    defaults = {
      arn      = "arn:aws:elasticloadbalancing:us-east-1:111111111111:loadbalancer/net/broker/0123456789abcdef"
      dns_name = "internal-huellamap-qa-storage-broker.example"
    }
  }
}

variables {
  name                            = "huellamap-qa-storage-broker"
  environment                     = "qa"
  account_id                      = "111111111111"
  region                          = "us-east-1"
  vpc_id                          = "vpc-00000000000000001"
  vpc_cidr                        = "10.10.0.0/16"
  subnet_ids                      = ["subnet-00000000000000001", "subnet-00000000000000002"]
  ami_id                          = "ami-00000000000000001"
  bucket_name                     = "huellamap-qa-111111111111-photos"
  certificate_parameter_prefix    = "/huellamap/qa/storage-broker"
  reports_secret_parameter_prefix = "/huellamap/qa/reports-service/ecs"
  renewer_image                   = "111111111111.dkr.ecr.us-east-1.amazonaws.com/huellamap/reports-service@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  client_security_group_id        = "sg-00000000000000002"
  instance_profile_name           = "LabInstanceProfile"
  role_name                       = "LabRole"
}

run "qa_two_az_private_broker" {
  command = plan

  override_data {
    target = data.aws_subnet.selected["secondary"]
    values = {
      vpc_id               = "vpc-00000000000000001"
      availability_zone_id = "use1-az2"
      cidr_block           = "10.10.16.0/20"
    }
  }

  assert {
    condition = (
      aws_lb.this.internal &&
      aws_lb_listener.this.port == 8443 &&
      aws_lb_target_group.this.port == 8443 &&
      length(aws_instance.this) == 2 &&
      length(aws_lb_target_group_attachment.this) == 2
    )
    error_message = "The broker needs an internal TCP NLB and two hosts in two subnets."
  }

  assert {
    condition = (
      aws_instance.this["primary"].metadata_options[0].http_tokens == "required" &&
      aws_instance.this["primary"].root_block_device[0].encrypted &&
      aws_instance.this["secondary"].metadata_options[0].http_tokens == "required" &&
      aws_instance.this["secondary"].root_block_device[0].encrypted &&
      length(aws_instance.this["primary"].user_data_base64) > 0 &&
      # The services run as their own users and must be able to execute the shared environment.
      strcontains(local.user_data_rendered["primary"], "umask 022\npython3 -m venv /opt/hm36-storage/venv") &&
      length(aws_instance.this["primary"].user_data_base64) <= 21848
    )
    error_message = "Broker hosts must require IMDSv2, encrypted root volumes and fit EC2 user data."
  }

  assert {
    condition = (
      aws_vpc_security_group_ingress_rule.host_nlb.from_port == 8443 &&
      aws_vpc_security_group_ingress_rule.host_nlb.referenced_security_group_id == aws_security_group.nlb.id &&
      aws_vpc_security_group_ingress_rule.host_nlb.cidr_ipv4 == null &&
      aws_vpc_security_group_ingress_rule.nlb_client["reports"].referenced_security_group_id == var.client_security_group_id &&
      aws_vpc_security_group_ingress_rule.nlb_client["reports"].cidr_ipv4 == null
    )
    error_message = "Broker ingress must be security-group scoped only."
  }

  assert {
    condition = (
      aws_vpc_security_group_egress_rule.host_imds.cidr_ipv4 == "169.254.169.254/32" &&
      aws_vpc_security_group_egress_rule.host_imds.from_port == 80 &&
      aws_vpc_security_group_egress_rule.host_https.from_port == 443
    )
    error_message = "Credential acquisition needs IMDS on 80 and S3/SSM need HTTPS on 443."
  }

  assert {
    condition = (
      output.security_group_id == aws_security_group.nlb.id &&
      startswith(output.origin, "https://") &&
      output.reports_secrets["BROKER_CLIENT_P12"] == "arn:aws:ssm:us-east-1:111111111111:parameter/huellamap/qa/reports-service/ecs/BROKER_CLIENT_P12"
    )
    error_message = "Outputs must expose the private NLB origin, SG and Reports secret ARNs."
  }
}

run "prod_uses_account_scoped_inputs" {
  command = plan

  variables {
    name                         = "huellamap-prod-storage-broker"
    environment                  = "prod"
    account_id                   = "222222222222"
    region                       = "us-west-2"
    vpc_id                       = "vpc-00000000000000009"
    vpc_cidr                     = "10.20.0.0/16"
    subnet_ids                   = ["subnet-00000000000000009", "subnet-0000000000000000a"]
    bucket_name                  = "huellamap-prod-222222222222-photos"
    certificate_parameter_prefix = "/huellamap/prod/storage-broker"
    renewer_image                = "222222222222.dkr.ecr.us-west-2.amazonaws.com/huellamap/reports-service@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    client_security_group_id     = null
  }

  override_data {
    target = data.aws_subnet.selected["secondary"]
    values = {
      vpc_id               = "vpc-00000000000000009"
      availability_zone_id = "usw2-az2"
      cidr_block           = "10.20.16.0/20"
    }
  }

  override_data {
    target = data.aws_subnet.selected["primary"]
    values = {
      vpc_id               = "vpc-00000000000000009"
      availability_zone_id = "usw2-az1"
      cidr_block           = "10.20.0.0/20"
    }
  }

  assert {
    condition = (
      strcontains(local.user_data_rendered["primary"], "STORAGE_ROLE_ARN='arn:aws:iam::222222222222:role/LabRole'") &&
      length(aws_vpc_security_group_ingress_rule.nlb_client) == 0 &&
      output.renewer_image == var.renewer_image
    )
    error_message = "PROD must use its own account inputs and no implicit NLB ingress."
  }
}

run "reject_single_subnet" {
  command = plan

  variables {
    subnet_ids = ["subnet-00000000000000001"]
  }

  expect_failures = [var.subnet_ids]
}

run "reject_prefix_traversal" {
  command = plan

  variables {
    object_prefix = "report-images/../"
  }

  override_data {
    target = data.aws_subnet.selected["secondary"]
    values = {
      vpc_id               = "vpc-00000000000000001"
      availability_zone_id = "use1-az2"
      cidr_block           = "10.10.16.0/20"
    }
  }

  expect_failures = [var.object_prefix]
}
