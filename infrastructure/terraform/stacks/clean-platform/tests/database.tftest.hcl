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
      address            = "huellamap-prod-postgres.example.us-east-1.rds.amazonaws.com"
      master_user_secret = [{ secret_arn = "arn:aws:secretsmanager:us-east-1:222222222222:secret:admin" }]
    }
  }
}

variables {
  environment          = "prod"
  expected_account_id  = "222222222222"
  vpc_cidr             = "10.30.0.0/16"
  public_subnet_cidrs  = ["10.30.0.0/24", "10.30.1.0/24"]
  private_subnet_cidrs = ["10.30.2.0/24", "10.30.3.0/24"]

  postgres_rds = {
    engine_version = "16.16"
    instance_class = "db.t4g.micro"
  }
}

run "bootstrap_task_is_opt_in" {
  command = plan

  override_data {
    target = data.aws_caller_identity.current
    values = { account_id = "222222222222" }
  }

  assert {
    condition     = length(aws_ecs_task_definition.database_bootstrap) == 0 && length(aws_s3_bucket_policy.database_restore) == 0 && output.database_bootstrap == null
    error_message = "The database bootstrap must be disabled by default."
  }
}

run "bootstrap_task_uses_the_secrets_of_its_environment" {
  command = plan

  variables {
    database_bootstrap = {
      execution_role_arn = "arn:aws:iam::222222222222:role/Bootstrap"
      rds_ca_sha256      = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
    }
    database_restore_storage = true
  }

  override_data {
    target = data.aws_caller_identity.current
    values = { account_id = "222222222222" }
  }

  assert {
    condition = alltrue([
      for secret in jsondecode(aws_ecs_task_definition.database_bootstrap["task"].container_definitions)[1].secrets :
      startswith(secret.name, "PASSWORD_") ? startswith(secret.valueFrom, "arn:aws:ssm:us-east-1:222222222222:parameter/huellamap/prod/") :
      startswith(secret.valueFrom, "arn:aws:secretsmanager:us-east-1:222222222222:secret:admin:")
    ])
    error_message = "Every secret must belong to the environment and account of the stack."
  }

  assert {
    condition = (
      aws_s3_bucket_policy.database_restore[0].bucket == "huellamap-restore-prod-222222222222" &&
      aws_s3_bucket_public_access_block.database_restore[0].block_public_policy &&
      one(one(aws_s3_bucket_server_side_encryption_configuration.database_restore[0].rule).apply_server_side_encryption_by_default).sse_algorithm == "aws:kms"
    )
    error_message = "The restore storage must be private and encrypted."
  }

  assert {
    # ECS rejects task definitions over 64 KiB.
    condition     = length(aws_ecs_task_definition.database_bootstrap["task"].container_definitions) < 60000
    error_message = "The task definition is too large."
  }
}

run "search_role_pilot_uses_separate_qa_secret_references" {
  command = plan
  variables {
    environment = "qa"
    database_bootstrap = {
      execution_role_arn    = "arn:aws:iam::222222222222:role/Bootstrap"
      rds_ca_sha256         = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
      search_role_isolation = true
    }
  }

  override_data {
    target = data.aws_caller_identity.current
    values = { account_id = "222222222222" }
  }

  assert {
    condition = {
      for entry in jsondecode(aws_ecs_task_definition.database_bootstrap["task"].container_definitions)[1].secrets :
      entry.name => entry.valueFrom if startswith(entry.name, "PASSWORD_SEARCH")
      } == {
      PASSWORD_SEARCH_RUNTIME  = "arn:aws:ssm:us-east-1:222222222222:parameter/huellamap/qa/search/db-password"
      PASSWORD_SEARCH_MIGRATOR = "arn:aws:ssm:us-east-1:222222222222:parameter/huellamap/qa/search/migrator-password"
    }
    error_message = "Only the split Search credentials must be injected for the Search pilot."
  }
}

run "search_role_pilot_rejects_prod" {
  command = plan
  variables {
    database_bootstrap = {
      execution_role_arn    = "arn:aws:iam::222222222222:role/Bootstrap"
      rds_ca_sha256         = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
      search_role_isolation = true
    }
  }

  override_data {
    target = data.aws_caller_identity.current
    values = { account_id = "222222222222" }
  }

  expect_failures = [aws_security_group.database_bootstrap]
}
