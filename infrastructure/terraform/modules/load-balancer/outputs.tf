output "load_balancer_arn" {
  description = "ARN of the Application Load Balancer"
  value       = aws_lb.this.arn
}

output "load_balancer_name" {
  description = "Name of the Application Load Balancer"
  value       = aws_lb.this.name
}

output "load_balancer_dns_name" {
  description = "Public DNS name of the Application Load Balancer"
  value       = aws_lb.this.dns_name
}

output "load_balancer_zone_id" {
  description = "Canonical hosted zone ID of the Application Load Balancer, used for Route 53 alias records"
  value       = aws_lb.this.zone_id
}

output "load_balancer_arn_suffix" {
  description = "ARN suffix used to build CloudWatch metric dimensions"
  value       = aws_lb.this.arn_suffix
}

output "http_listener_arn" {
  description = "ARN of the HTTP listener"
  value       = aws_lb_listener.http.arn
}

output "https_listener_arn" {
  description = "ARN of the HTTPS listener, null when the HTTPS listener is disabled"
  value       = try(aws_lb_listener.https[0].arn, null)
}

output "target_group_arn" {
  description = "ARN of the target group referenced by default_target_group_key"
  value       = try(aws_lb_target_group.this[var.default_target_group_key].arn, null)
}

output "target_group_arns" {
  description = "Map of target group keys to ARNs"
  value       = { for key, target_group in aws_lb_target_group.this : key => target_group.arn }
}

output "target_group_arn_suffix" {
  description = "ARN suffix of the default target group, used to build CloudWatch metric dimensions"
  value       = try(aws_lb_target_group.this[var.default_target_group_key].arn_suffix, null)
}

output "target_group_names" {
  description = "Map of target group keys to names"
  value       = { for key, target_group in aws_lb_target_group.this : key => target_group.name }
}
