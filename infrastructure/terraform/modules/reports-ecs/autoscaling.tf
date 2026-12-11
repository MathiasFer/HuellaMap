resource "aws_appautoscaling_target" "reports" {
  count              = var.config.autoscaling == null ? 0 : 1
  min_capacity       = 1
  max_capacity       = 2
  resource_id        = "service/${aws_ecs_cluster.this.name}/${aws_ecs_service.this.name}"
  scalable_dimension = "ecs:service:DesiredCount"
  service_namespace  = "ecs"
}

resource "aws_appautoscaling_policy" "reports_cpu" {
  count              = var.config.autoscaling == null ? 0 : 1
  name               = "reports-cpu"
  policy_type        = "TargetTrackingScaling"
  resource_id        = aws_appautoscaling_target.reports[0].resource_id
  scalable_dimension = aws_appautoscaling_target.reports[0].scalable_dimension
  service_namespace  = aws_appautoscaling_target.reports[0].service_namespace

  target_tracking_scaling_policy_configuration {
    target_value       = 60
    scale_out_cooldown = var.config.autoscaling.scale_out_cooldown
    scale_in_cooldown  = var.config.autoscaling.scale_in_cooldown

    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageCPUUtilization"
    }
  }
}
