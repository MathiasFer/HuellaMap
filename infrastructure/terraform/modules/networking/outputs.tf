output "vpc_id" {
  description = "Identifier of the HuellaMap VPC"
  value       = aws_vpc.this.id
}

output "vpc_arn" {
  description = "ARN of the HuellaMap VPC"
  value       = aws_vpc.this.arn
}

output "vpc_cidr_block" {
  description = "IPv4 CIDR block of the HuellaMap VPC"
  value       = aws_vpc.this.cidr_block
}

output "availability_zones" {
  description = "Availability zones spanned by the subnets, in subnet index order"
  value       = local.availability_zones
}

output "public_subnet_ids" {
  description = "Identifiers of the public subnets, ordered by availability zone index"
  value       = aws_subnet.public[*].id
}

output "private_subnet_ids" {
  description = "Identifiers of the private subnets, ordered by availability zone index"
  value       = aws_subnet.private[*].id
}

output "public_subnet_cidrs" {
  description = "IPv4 CIDR blocks of the public subnets, ordered by availability zone index"
  value       = aws_subnet.public[*].cidr_block
}

output "private_subnet_cidrs" {
  description = "IPv4 CIDR blocks of the private subnets, ordered by availability zone index"
  value       = aws_subnet.private[*].cidr_block
}

output "public_subnet_ids_by_az" {
  description = "Map of availability zone to public subnet identifier"
  value       = { for index, az in local.availability_zones : az => aws_subnet.public[index].id }
}

output "private_subnet_ids_by_az" {
  description = "Map of availability zone to private subnet identifier"
  value       = { for index, az in local.availability_zones : az => aws_subnet.private[index].id }
}

output "internet_gateway_id" {
  description = "Identifier of the internet gateway attached to the VPC"
  value       = aws_internet_gateway.this.id
}

output "public_route_table_id" {
  description = "Identifier of the public route table with the default route to the internet gateway"
  value       = aws_route_table.public.id
}

output "private_route_table_id" {
  description = "Identifier of the private route table with no internet route"
  value       = aws_route_table.private.id
}

output "s3_gateway_endpoint_id" {
  description = "Identifier of the S3 gateway endpoint, null when disabled"
  value       = local.s3_gateway_endpoint_id
}
