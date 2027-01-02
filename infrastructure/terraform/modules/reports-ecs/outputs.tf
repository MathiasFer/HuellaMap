output "pilot" {
  value = {
    cluster          = aws_ecs_cluster.this.name
    service          = aws_ecs_service.this.name
    target_group_arn = aws_lb_target_group.this.arn
    log_group        = aws_cloudwatch_log_group.this.name
  }
}

output "private_target_group_arn" {
  description = "Target group of the private load balancer."
  value       = one([for group in aws_lb_target_group.intermediary_api : group.arn])
}

output "cluster_arn" {
  value = aws_ecs_cluster.this.arn
}

output "event_ports" {
  description = "Ports of the data host that the task can reach."
  value       = { for name, rule in aws_vpc_security_group_egress_rule.events : name => rule.from_port }
}

output "security_group_id" {
  value = aws_security_group.task.id
}
