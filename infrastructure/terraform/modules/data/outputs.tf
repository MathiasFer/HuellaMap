output "instance_id" {
  description = "Identifier of the dedicated data EC2 instance"
  value       = aws_instance.this.id
}

output "instance_arn" {
  description = "ARN of the dedicated data EC2 instance"
  value       = aws_instance.this.arn
}

output "private_ip" {
  description = "Stable private IPv4 address of the data host inside the VPC"
  value       = var.private_ip
}

output "public_ip" {
  description = "Public IPv4 address of the data host used exclusively for outbound internet access"
  value       = aws_instance.this.public_ip
}

output "data_volume_id" {
  description = "Identifier of the persistent gp3 EBS volume attached to the data host"
  value       = aws_ebs_volume.this.id
}

output "postgres_host" {
  description = "Private hostname or IP address of the PostgreSQL service"
  value       = var.private_ip
}

output "postgres_port" {
  description = "TCP port of the PostgreSQL service"
  value       = var.postgres_port
}

output "postgres_endpoint" {
  description = "Combined private host:port endpoint for PostgreSQL"
  value       = "${var.private_ip}:${var.postgres_port}"
}

output "kafka_bootstrap_servers" {
  description = "Bootstrap servers string for Apache Kafka producers and consumers"
  value       = "${var.private_ip}:${var.kafka_port}"
}

output "kafka_port" {
  description = "TCP port of the Apache Kafka broker"
  value       = var.kafka_port
}

output "elasticsearch_endpoint" {
  description = "HTTP endpoint for Elasticsearch REST API queries"
  value       = "http://${var.private_ip}:${var.elasticsearch_port}"
}

output "elasticsearch_port" {
  description = "TCP port of the Elasticsearch service"
  value       = var.elasticsearch_port
}

output "secret_parameter_prefix" {
  description = "SSM Parameter Store prefix where data service credentials are stored"
  value       = local.secret_parameter_prefix
}
