variable "enable_scaling" {
  type    = bool
  default = false
}
resource "aws_appautoscaling_target" "reports" {
  count              = var.enable_scaling ? 1 : 0
  min_capacity       = 1
  max_capacity       = 2
  resource_id        = "service/huellamap-qa-identity-fargate/${aws_ecs_service.reports.name}"
  scalable_dimension = "ecs:service:DesiredCount"
  service_namespace  = "ecs"
}
resource "aws_appautoscaling_policy" "reports" {
  count              = var.enable_scaling ? 1 : 0
  name               = "hm36-isolated-reports-cpu"
  policy_type        = "TargetTrackingScaling"
  resource_id        = aws_appautoscaling_target.reports[0].resource_id
  scalable_dimension = aws_appautoscaling_target.reports[0].scalable_dimension
  service_namespace  = aws_appautoscaling_target.reports[0].service_namespace
  target_tracking_scaling_policy_configuration {
    target_value       = 15
    scale_in_cooldown  = 30
    scale_out_cooldown = 30
    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageCPUUtilization"
    }
  }
}
