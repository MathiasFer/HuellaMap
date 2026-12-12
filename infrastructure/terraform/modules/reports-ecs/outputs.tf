output "pilot" {
  value = {
    cluster          = aws_ecs_cluster.this.name
    service          = aws_ecs_service.this.name
    target_group_arn = aws_lb_target_group.this.arn
    log_group        = aws_cloudwatch_log_group.this.name
  }
}

output "cluster_arn" {
  value = aws_ecs_cluster.this.arn
}
