# HM-46: offline checks of the reconciled Identity configuration with the canonical QA inputs.
# Run from stacks/platform:
#   terraform init -backend=false && terraform test -var-file=../../environments/qa/env.tfvars

mock_provider "aws" {
  override_during = plan

  override_data {
    target = data.aws_caller_identity.current
    values = { account_id = "485209667102" }
  }
  override_data {
    target = data.aws_ssm_parameter.qa_identity_compute["live"]
    values = { value = "ecs" }
  }
  override_data {
    target = data.aws_ssm_parameter.qa_reports_compute["live"]
    values = { value = "ecs" }
  }
  override_data {
    target = module.networking.data.aws_availability_zones.available
    values = { names = ["us-east-1a", "us-east-1b"] }
  }
  override_data {
    target = module.compute.data.aws_iam_instance_profile.lab
    values = { arn = "arn:aws:iam::485209667102:instance-profile/LabInstanceProfile" }
  }
  override_resource {
    target = module.ecr.aws_ecr_repository.this
    values = { repository_url = "485209667102.dkr.ecr.us-east-1.amazonaws.com/huellamap/service" }
  }
  override_resource {
    target = module.postgres_rds[0].aws_db_instance.this
    values = { address = "huellamap-qa-postgres.example.us-east-1.rds.amazonaws.com" }
  }
  override_data {
    target = module.frontend_s3.data.aws_iam_policy_document.bucket
    values = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
}

run "live_identity_matches_the_deployed_service" {
  command = plan

  assert {
    condition     = aws_ecs_service.qa_identity["live"].name == "huellamap-qa-identity" && aws_ecs_service.qa_identity["live"].desired_count == 1
    error_message = "The live Identity service name and desired count must stay as deployed."
  }

  assert {
    condition     = aws_ecs_task_definition.qa_identity["live"].family == "huellamap-qa-identity" && aws_ecs_task_definition.qa_identity["live"].cpu == "1024" && aws_ecs_task_definition.qa_identity["live"].memory == "3072"
    error_message = "The live Identity task definition family and size must stay as deployed."
  }

  assert {
    condition     = strcontains(aws_ecs_task_definition.qa_identity["live"].container_definitions, "@sha256:8223d2afbbdeaa2c9fc0754a594b60e56193fa3da5bf550c17661537c2c5f3b6")
    error_message = "The live Identity image must be referenced by its deployed digest."
  }

  assert {
    condition     = aws_lb_listener_rule.qa_identity["live"].priority == 240 && aws_lb_target_group.qa_identity["live"].health_check[0].path == "/auth/realms/huellamap/.well-known/openid-configuration"
    error_message = "The /auth routing priority and readiness health check must stay as deployed."
  }

  assert {
    condition     = aws_ecs_service.identity_pilot[0].desired_count == 0
    error_message = "The parked Identity pilot must not run tasks."
  }

  assert {
    condition     = strcontains(aws_ecs_task_definition.identity_pilot[0].container_definitions, filebase64("${path.module}/files/identity-pilot-oidc-probe.py"))
    error_message = "The parked pilot must embed the pinned OIDC probe, not the live test file."
  }
}
