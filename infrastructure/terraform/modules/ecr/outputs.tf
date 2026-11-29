output "repository_names" {
  description = "Map of service keys to repository names"
  value       = { for key, repository in aws_ecr_repository.this : key => repository.name }
}

output "repository_urls" {
  description = "Map of service keys to full repository URLs including the registry host"
  value       = { for key, repository in aws_ecr_repository.this : key => repository.repository_url }
}

output "repository_arns" {
  description = "Map of service keys to repository ARNs"
  value       = { for key, repository in aws_ecr_repository.this : key => repository.arn }
}

output "registry_id" {
  description = "AWS account ID that owns the registry"
  value       = try(values(aws_ecr_repository.this)[0].registry_id, null)
}

output "registry_url" {
  description = "Registry host URL without a repository path"
  value       = try(split("/", values(aws_ecr_repository.this)[0].repository_url)[0], null)
}
