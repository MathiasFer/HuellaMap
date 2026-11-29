output "launch_template_id" {
  description = "Identifier of the application launch template"
  value       = aws_launch_template.this.id
}

output "launch_template_latest_version" {
  description = "Latest version number of the application launch template"
  value       = aws_launch_template.this.latest_version
}

output "launch_template_name" {
  description = "Name of the application launch template"
  value       = aws_launch_template.this.name
}

output "autoscaling_group_name" {
  description = "Name of the application Auto Scaling Group"
  value       = aws_autoscaling_group.this.name
}

output "autoscaling_group_arn" {
  description = "ARN of the application Auto Scaling Group"
  value       = aws_autoscaling_group.this.arn
}

output "scaling_policy_arn" {
  description = "ARN of the CPU target tracking scaling policy"
  value       = aws_autoscaling_policy.cpu_target_tracking.arn
}

output "ami_id" {
  description = "AMI identifier resolved for the launch template"
  value       = local.ami_id
}

output "instance_profile_arn" {
  description = "ARN of the instance profile attached to the application instances"
  value       = data.aws_iam_instance_profile.lab.arn
}
