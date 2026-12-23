mock_provider "aws" {}

variables {
  name               = "huellamap-qa-postgres"
  vpc_id             = "vpc-00000000000000001"
  private_subnet_ids = ["subnet-00000000000000001", "subnet-00000000000000002"]
  application_security_group_ids = {
    ec2 = "sg-00000000000000001"
    ecs = "sg-00000000000000002"
  }
  config = {
    engine_version        = "16.16"
    instance_class        = "db.t4g.small"
    storage_gib           = 20
    backup_retention_days = 7
    multi_az              = false
    final_snapshot_suffix = "final-v1"
  }
}

run "private_encrypted_postgres" {
  command = plan

  assert {
    condition = (
      !aws_db_instance.this.publicly_accessible &&
      aws_db_instance.this.storage_encrypted &&
      aws_db_instance.this.manage_master_user_password &&
      aws_db_instance.this.deletion_protection &&
      !aws_db_instance.this.skip_final_snapshot &&
      aws_db_instance.this.backup_retention_period == 7
    )
    error_message = "RDS must retain privacy, encryption, managed credentials, backups and deletion safeguards."
  }
  assert {
    condition = contains(
      [for parameter in aws_db_parameter_group.this.parameter : "${parameter.name}=${parameter.value}"],
      "rds.force_ssl=1",
    )
    error_message = "RDS must require TLS."
  }
  assert {
    condition = alltrue([
      for rule in aws_vpc_security_group_ingress_rule.application :
      rule.from_port == 5432 && rule.to_port == 5432 &&
      rule.referenced_security_group_id != null &&
      rule.cidr_ipv4 == null && rule.cidr_ipv6 == null
    ]) && length(aws_vpc_security_group_ingress_rule.application) == 2
    error_message = "Only explicit application security groups may reach PostgreSQL."
  }
}
run "reject_single_subnet" {
  command = plan
  variables {
    private_subnet_ids = ["subnet-00000000000000001"]
  }
  expect_failures = [var.private_subnet_ids]
}
run "a_permanent_database_is_guarded" {
  command = plan
  assert {
    condition     = length(terraform_data.protected) == 1
    error_message = "A permanent database needs the resource that blocks its destruction."
  }
}
run "a_disposable_database_is_rebuilt_from_a_snapshot" {
  command = plan
  variables {
    config = {
      engine_version        = "16.16"
      instance_class        = "db.t4g.small"
      storage_gib           = 20
      backup_retention_days = 7
      multi_az              = false
      final_snapshot_suffix = "final-v1"
      disposable            = true
      snapshot_identifier   = "huellamap-qa-postgres-one"
    }
  }
  assert {
    condition = (
      length(terraform_data.protected) == 0 && aws_db_instance.this.skip_final_snapshot &&
      aws_db_instance.this.deletion_protection && aws_db_instance.this.snapshot_identifier == "huellamap-qa-postgres-one"
    )
    error_message = "A disposable database keeps its deletion protection until the teardown."
  }
}
run "a_permanent_database_keeps_its_deletion_protection" {
  command = plan
  variables {
    config = {
      engine_version        = "16.16"
      instance_class        = "db.t4g.small"
      storage_gib           = 20
      backup_retention_days = 7
      multi_az              = false
      final_snapshot_suffix = "final-v1"
      deletion_protection   = false
    }
  }
  expect_failures = [var.config]
}
