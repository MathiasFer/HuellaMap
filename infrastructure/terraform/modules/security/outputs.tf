output "alb_security_group_id" {
  description = "Identifier of the load balancer security group"
  value       = aws_security_group.alb.id
}

output "app_security_group_id" {
  description = "Identifier of the application tier security group"
  value       = aws_security_group.app.id
}

output "data_security_group_id" {
  description = "Identifier of the data tier security group"
  value       = aws_security_group.data.id
}

output "alb_security_group_arn" {
  description = "ARN of the load balancer security group"
  value       = aws_security_group.alb.arn
}

output "app_security_group_arn" {
  description = "ARN of the application tier security group"
  value       = aws_security_group.app.arn
}

output "data_security_group_arn" {
  description = "ARN of the data tier security group"
  value       = aws_security_group.data.arn
}

output "security_group_ids" {
  description = "Map of security group roles to identifiers, ready for load balancer and autoscaling resources"
  value = {
    alb  = aws_security_group.alb.id
    app  = aws_security_group.app.id
    data = aws_security_group.data.id
  }
}
