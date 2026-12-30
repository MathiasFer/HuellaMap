provider "aws" {
  region              = var.aws_region
  allowed_account_ids = [var.expected_account_id]

  default_tags {
    tags = {
      Project     = "HuellaMap"
      Environment = var.environment
      ManagedBy   = "Terraform"
      Component   = "Platform"
    }
  }
}
