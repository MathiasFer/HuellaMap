mock_provider "aws" {
  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b"] }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "111111111111" }
  }
}

variables {
  environment          = "qa"
  expected_account_id  = "111111111111"
  vpc_cidr             = "10.10.0.0/16"
  public_subnet_cidrs  = ["10.10.0.0/20", "10.10.16.0/20"]
  private_subnet_cidrs = ["10.10.32.0/20", "10.10.48.0/20"]
  certificate_domains  = ["qa.example.org"]
  photo_bucket_name    = "huellamap-photos-qa-111111111111"
}

run "persistent_resources" {
  command = plan

  assert {
    condition     = aws_ebs_volume.data.encrypted && aws_ebs_volume.data.size == 50 && aws_ebs_volume.data.tags.Name == "huellamap-qa-data"
    error_message = "The volume must be encrypted and keep the name that the backup looks for."
  }
  assert {
    condition     = aws_s3_bucket_public_access_block.report_photos[0].restrict_public_buckets && aws_acm_certificate.public[0].validation_method == "DNS"
    error_message = "The photos must stay private and the certificate must use DNS validation."
  }
}

run "volume_from_a_backup" {
  command = plan
  variables {
    data_volume = { snapshot_id = "snap-0123456789abcdef0" }
  }
  assert {
    condition     = aws_ebs_volume.data.snapshot_id == "snap-0123456789abcdef0"
    error_message = "A lost volume must come back from its snapshot."
  }
}

run "new_registries_do_not_touch_the_protected_ones" {
  command = plan
  variables {
    integration_repositories = ["map-service", "scraper-image-lambda"]
  }
  assert {
    condition     = length(module.ecr.repository_arns) == 6 && toset(keys(terraform_data.protected_registry)) == toset(["map-service", "scraper-image-lambda"])
    error_message = "The first registries must keep their protection, and the new ones must have their own."
  }
  assert {
    condition     = one(aws_s3_bucket_lifecycle_configuration.uploads[*].rule[0].filter[0].prefix) == "incoming/"
    error_message = "Only the original uploads expire."
  }
}

run "prod_is_not_disposable" {
  command = plan
  variables {
    environment = "prod"
  }
  expect_failures = [var.environment]
}

run "another_account" {
  command = plan
  variables {
    expected_account_id = "222222222222"
  }
  expect_failures = [terraform_data.account_guard]
}
