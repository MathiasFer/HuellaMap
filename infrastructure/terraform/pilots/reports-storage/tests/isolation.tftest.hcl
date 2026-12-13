mock_provider "aws" {}

variables {
  network = {
    vpc                = "vpc-00000000000000001"
    subnets            = ["subnet-00000000000000001"]
    broker_group       = "sg-00000000000000001"
    isolated_rds_group = "sg-00000000000000002"
    probe_group        = "sg-00000000000000003"
  }
  image = "485209667102.dkr.ecr.us-east-1.amazonaws.com/hm36-storage-reports-pilot-fixture@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  targets = {
    rds_ca_sha256   = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    rds_host        = "pilot.abc123.us-east-1.rds.amazonaws.com"
    broker_origin   = "https://10.10.10.20:8443"
    s3_signing_host = "hm36-qa-storage-poc-485209667102-1234abcd.s3.us-east-1.amazonaws.com"
    oidc_issuer     = "https://10.10.10.20:8444/pilot"
  }
}

run "parked_without_application_aws_identity" {
  command = plan

  assert {
    condition     = aws_ecs_service.reports.desired_count == 0 && !aws_ecs_service.reports.enable_execute_command
    error_message = "The isolated task should default to zero desired tasks with ECS Exec disabled."
  }

  assert {
    condition     = aws_ecs_task_definition.reports.task_role_arn == null
    error_message = "The Reports container must have no AWS task identity."
  }
}

run "allow_two_isolated_replicas" {
  command = plan

  variables {
    desired_count = 2
  }

  assert {
    condition     = aws_ecs_service.reports.desired_count == 2
    error_message = "The pilot needs a bounded two-replica rehearsal."
  }
}

run "reject_live_rds_security_group" {
  command = plan

  variables {
    network = {
      vpc                = "vpc-00000000000000001"
      subnets            = ["subnet-00000000000000001"]
      broker_group       = "sg-00000000000000001"
      isolated_rds_group = "sg-07c77796530ecd798"
      probe_group        = "sg-00000000000000003"
    }
  }

  expect_failures = [aws_security_group.tasks]
}

run "use_read_only_rotating_identity_without_application_aws_identity" {
  command = plan

  variables {
    targets = {
      rds_ca_sha256   = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
      rds_host        = "pilot.abc123.us-east-1.rds.amazonaws.com"
      broker_origin   = "https://hm36-full-acceptance-broker-abc123.elb.us-east-1.amazonaws.com:8443"
      s3_signing_host = "hm36-qa-storage-poc-485209667102-1234abcd.s3.us-east-1.amazonaws.com"
      oidc_issuer     = "https://10.10.10.20:8444/pilot"
    }
    certificate_delivery = {
      file_system  = "fs-00000000000000001"
      access_point = "fsap-00000000000000001"
    }
    network = {
      vpc                  = "vpc-00000000000000001"
      subnets              = ["subnet-00000000000000001"]
      broker_group         = "sg-00000000000000001"
      isolated_rds_group   = "sg-00000000000000002"
      probe_group          = "sg-00000000000000003"
      storage_client_group = "sg-00000000000000004"
    }
  }

  assert {
    condition = (
      aws_ecs_task_definition.reports.task_role_arn == null &&
      one(aws_ecs_task_definition.reports.volume).efs_volume_configuration[0].transit_encryption == "ENABLED" &&
      one(aws_ecs_task_definition.reports.volume).efs_volume_configuration[0].authorization_config[0].iam == "DISABLED"
    )
    error_message = "The certificate share must use verified EFS transport without assigning task AWS credentials."
  }

  assert {
    condition = (
      jsondecode(aws_ecs_task_definition.reports.container_definitions)[0].mountPoints[0].readOnly &&
      !contains([for secret in jsondecode(aws_ecs_task_definition.reports.container_definitions)[0].secrets : secret.name], "PILOT_CLIENT_P12") &&
      !contains(keys(aws_vpc_security_group_egress_rule.dependencies), "storage")
    )
    error_message = "Reports must read the rotating identity from the isolated volume and reach storage only through the NLB."
  }
}

run "csr_renewal_uses_task_local_volume_and_no_task_role" {
  command = plan
  variables {
    csr_renewal_image = "485209667102.dkr.ecr.us-east-1.amazonaws.com/hm36-storage-reports-pilot-fixture@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    targets = {
      rds_ca_sha256   = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
      rds_host        = "pilot.abc123.us-east-1.rds.amazonaws.com"
      broker_origin   = "https://hm36-full-acceptance-broker-abc123.elb.us-east-1.amazonaws.com:8443"
      s3_signing_host = "hm36-qa-storage-poc-485209667102-1234abcd.s3.us-east-1.amazonaws.com"
      oidc_issuer     = "https://10.10.10.20:8444/pilot"
    }
    network = {
      vpc                  = "vpc-00000000000000001"
      subnets              = ["subnet-00000000000000001"]
      broker_group         = "sg-00000000000000001"
      isolated_rds_group   = "sg-00000000000000002"
      probe_group          = "sg-00000000000000003"
      storage_client_group = "sg-00000000000000004"
    }
  }
  assert {
    condition = (
      aws_ecs_task_definition.reports.task_role_arn == null &&
      length(jsondecode(aws_ecs_task_definition.reports.container_definitions)) == 3 &&
      length(one(aws_ecs_task_definition.reports.volume).efs_volume_configuration) == 0
    )
    error_message = "The CSR sidecar must use a task-local volume without a task role."
  }
}
