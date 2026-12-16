provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project     = "HuellaMap"
      Environment = "shared"
      ManagedBy   = "Terraform"
      Component   = "Infrastructure"
      Sprint      = "Sprint-1"
    }
  }
}
