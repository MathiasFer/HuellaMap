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

output "alb_arn" {
  description = "ARN of the internet facing Application Load Balancer"
  value       = module.load_balancer.load_balancer_arn
}

output "alb_name" {
  description = "Name of the internet facing Application Load Balancer"
  value       = module.load_balancer.load_balancer_name
}

output "alb_dns_name" {
  description = "Public DNS name of the Application Load Balancer"
  value       = module.load_balancer.load_balancer_dns_name
}

output "alb_zone_id" {
  description = "Canonical hosted zone ID of the Application Load Balancer, used for Route 53 alias records"
  value       = module.load_balancer.load_balancer_zone_id
}

output "alb_arn_suffix" {
  description = "ARN suffix of the Application Load Balancer, used to build CloudWatch metric dimensions"
  value       = module.load_balancer.load_balancer_arn_suffix
}

output "alb_http_listener_arn" {
  description = "ARN of the HTTP listener on port 80"
  value       = module.load_balancer.http_listener_arn
}

output "alb_https_listener_arn" {
  description = "ARN of the HTTPS listener, null while HTTPS is disabled"
  value       = module.load_balancer.https_listener_arn
}

output "alb_target_group_arn" {
  description = "ARN of the target group used by the default listener action"
  value       = module.load_balancer.target_group_arn
}

output "alb_target_group_arns" {
  description = "Map of target group keys to ARNs"
  value       = module.load_balancer.target_group_arns
}

output "alb_target_group_names" {
  description = "Map of target group keys to target group names"
  value       = module.load_balancer.target_group_names
}

output "alb_target_group_arn_suffix" {
  description = "ARN suffix of the default target group, used in CloudWatch metric dimensions"
  value       = module.load_balancer.target_group_arn_suffix
}

output "ecr_repository_names" {
  description = "Map of service keys to ECR repository names"
  value       = module.ecr.repository_names
}

output "ecr_repository_urls" {
  description = "Map of service keys to ECR repository URLs including the registry host"
  value       = module.ecr.repository_urls
}

output "ecr_repository_arns" {
  description = "Map of service keys to ECR repository ARNs"
  value       = module.ecr.repository_arns
}

output "ecr_registry_id" {
  description = "AWS account ID that owns the ECR registry"
  value       = module.ecr.registry_id
}

output "ecr_registry_url" {
  description = "ECR registry host URL without a repository path"
  value       = module.ecr.registry_url
}

output "compute_launch_template_id" {
  description = "Identifier of the application launch template"
  value       = module.compute.launch_template_id
}

output "compute_launch_template_latest_version" {
  description = "Latest version number of the application launch template"
  value       = module.compute.launch_template_latest_version
}

output "compute_autoscaling_group_name" {
  description = "Name of the application Auto Scaling Group"
  value       = module.compute.autoscaling_group_name
}

output "compute_autoscaling_group_arn" {
  description = "ARN of the application Auto Scaling Group"
  value       = module.compute.autoscaling_group_arn
}

output "compute_scaling_policy_arn" {
  description = "ARN of the CPU target tracking scaling policy"
  value       = module.compute.scaling_policy_arn
}

output "compute_ami_id" {
  description = "AMI identifier resolved for the application launch template"
  value       = module.compute.ami_id
}

output "compute_instance_profile_arn" {
  description = "ARN of the instance profile attached to the application instances"
  value       = module.compute.instance_profile_arn
}

output "data_instance_id" {
  description = "Identifier of the dedicated data EC2 instance"
  value       = module.data.instance_id
}

output "data_instance_arn" {
  description = "ARN of the dedicated data EC2 instance"
  value       = module.data.instance_arn
}

output "data_private_ip" {
  description = "Stable private IPv4 address of the data host inside the VPC"
  value       = module.data.private_ip
}

output "data_public_ip" {
  description = "Public IPv4 address of the data host used exclusively for outbound internet access"
  value       = module.data.public_ip
}

output "data_volume_id" {
  description = "Identifier of the persistent gp3 EBS volume attached to the data host"
  value       = module.data.data_volume_id
}

output "data_postgres_host" {
  description = "Private hostname or IP address of the PostgreSQL service"
  value       = module.data.postgres_host
}

output "data_postgres_port" {
  description = "TCP port of the PostgreSQL service"
  value       = module.data.postgres_port
}

output "data_postgres_endpoint" {
  description = "Combined private host:port endpoint for PostgreSQL"
  value       = module.data.postgres_endpoint
}

output "data_kafka_bootstrap_servers" {
  description = "Bootstrap servers string for Apache Kafka producers and consumers"
  value       = module.data.kafka_bootstrap_servers
}

output "data_kafka_port" {
  description = "TCP port of the Apache Kafka broker"
  value       = module.data.kafka_port
}

output "data_elasticsearch_endpoint" {
  description = "HTTP endpoint for Elasticsearch REST API queries"
  value       = module.data.elasticsearch_endpoint
}

output "data_elasticsearch_port" {
  description = "TCP port of the Elasticsearch service"
  value       = module.data.elasticsearch_port
}

output "data_secret_parameter_prefix" {
  description = "SSM Parameter Store prefix where data service credentials are stored"
  value       = module.data.secret_parameter_prefix
}

output "frontend_bucket_id" {
  description = "Name of the S3 bucket that stores frontend release artifacts"
  value       = module.frontend_s3.bucket_id
}

output "frontend_bucket_arn" {
  description = "ARN of the S3 bucket that stores frontend release artifacts"
  value       = module.frontend_s3.bucket_arn
}
