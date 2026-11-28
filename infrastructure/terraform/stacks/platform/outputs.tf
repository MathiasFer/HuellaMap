output "aws_account_id" {
  description = "AWS account that owns the deployed infrastructure"
  value       = data.aws_caller_identity.current.account_id
}

output "aws_region" {
  description = "AWS region of the deployed infrastructure"
  value       = var.aws_region
}

output "environment" {
  description = "Deployment environment of the applied configuration"
  value       = var.environment
}

output "vpc_id" {
  description = "Identifier of the HuellaMap VPC"
  value       = module.networking.vpc_id
}

output "vpc_arn" {
  description = "ARN of the HuellaMap VPC"
  value       = module.networking.vpc_arn
}

output "vpc_cidr_block" {
  description = "IPv4 CIDR block of the HuellaMap VPC"
  value       = module.networking.vpc_cidr_block
}

output "availability_zones" {
  description = "Availability zones spanned by the subnets, in subnet index order"
  value       = module.networking.availability_zones
}

output "public_subnet_ids" {
  description = "Identifiers of the public subnets, ordered by availability zone index"
  value       = module.networking.public_subnet_ids
}

output "private_subnet_ids" {
  description = "Identifiers of the private subnets, ordered by availability zone index"
  value       = module.networking.private_subnet_ids
}

output "public_subnet_cidrs" {
  description = "IPv4 CIDR blocks of the public subnets"
  value       = module.networking.public_subnet_cidrs
}

output "private_subnet_cidrs" {
  description = "IPv4 CIDR blocks of the private subnets"
  value       = module.networking.private_subnet_cidrs
}

output "public_subnet_ids_by_az" {
  description = "Map of availability zone to public subnet identifier"
  value       = module.networking.public_subnet_ids_by_az
}

output "private_subnet_ids_by_az" {
  description = "Map of availability zone to private subnet identifier"
  value       = module.networking.private_subnet_ids_by_az
}

output "internet_gateway_id" {
  description = "Identifier of the internet gateway attached to the VPC"
  value       = module.networking.internet_gateway_id
}

output "public_route_table_id" {
  description = "Identifier of the public route table with the default route to the internet gateway"
  value       = module.networking.public_route_table_id
}

output "private_route_table_id" {
  description = "Identifier of the private route table with no internet route"
  value       = module.networking.private_route_table_id
}

output "s3_gateway_endpoint_id" {
  description = "Identifier of the S3 gateway endpoint, null when disabled"
  value       = module.networking.s3_gateway_endpoint_id
}

output "alb_security_group_id" {
  description = "Security group for an internet facing Application Load Balancer"
  value       = module.security.alb_security_group_id
}

output "app_security_group_id" {
  description = "Security group for application targets behind the load balancer"
  value       = module.security.app_security_group_id
}

output "data_security_group_id" {
  description = "Security group for databases, caches and search clusters"
  value       = module.security.data_security_group_id
}

output "security_group_ids" {
  description = "Map of security group roles to identifiers"
  value       = module.security.security_group_ids
}

output "alb_subnet_ids" {
  description = "Public subnet identifiers to place an internet facing Application Load Balancer"
  value       = module.networking.public_subnet_ids
}

output "target_group_vpc_id" {
  description = "VPC identifier required by a target group"
  value       = module.networking.vpc_id
}

output "launch_template_security_group_ids" {
  description = "Security group identifiers for a launch template of application instances"
  value       = [module.security.app_security_group_id]
}

output "autoscaling_subnet_ids" {
  description = "Private subnet identifiers for an Auto Scaling Group. Private subnets have no internet route, review the egress trade off documented in the stack README before placing egress dependent workloads there."
  value       = module.networking.private_subnet_ids
}
