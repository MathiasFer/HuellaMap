provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project     = "HuellaMap"
      Environment = var.environment
      ManagedBy   = "Terraform"
      Component   = "Platform"
    }
  }
}
