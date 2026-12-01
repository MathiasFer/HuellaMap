output "state_bucket_name" {
  description = "Name of the Terraform state bucket"
  value       = local.state_bucket_name
}

output "state_bucket_arn" {
  description = "ARN of the Terraform state bucket"
  value       = "arn:aws:s3:::${local.state_bucket_name}"
}

output "aws_region" {
  description = "AWS deployment region"
  value       = var.aws_region
}

output "aws_account_id" {
  description = "Current AWS account identifier"
  value       = data.aws_caller_identity.current.account_id
}
