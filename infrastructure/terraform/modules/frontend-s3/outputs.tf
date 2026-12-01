output "bucket_id" {
  description = "Name (id) of the frontend artifact bucket"
  value       = local.bucket_name
}

output "bucket_arn" {
  description = "ARN of the frontend artifact bucket"
  value       = local.bucket_arn
}

output "bucket_regional_domain_name" {
  description = "Regional domain name of the frontend artifact bucket"
  value       = "${local.bucket_name}.s3.${data.aws_region.current.region}.amazonaws.com"
}
