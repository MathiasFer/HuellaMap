mock_provider "aws" {
  override_during = plan
}

run "application_and_data_ingress_use_peer_groups" {
  command = plan

  variables {
    environment = "prod"
    vpc_id      = "vpc-0123456789abcdef0"
  }

  assert {
    condition     = length(aws_security_group_rule.app_ingress_from_alb) == 1 && length(aws_security_group_rule.data_ingress_from_app) == 3
    error_message = "Plan must contain the expected application and data ingress rules."
  }
}

run "security_group_sources_are_linked" {
  command = apply

  variables {
    environment = "prod"
    vpc_id      = "vpc-0123456789abcdef0"
  }

  assert {
    condition = alltrue([
      for rule in aws_security_group_rule.app_ingress_from_alb :
      rule.source_security_group_id == aws_security_group.alb.id && length(coalesce(rule.cidr_blocks, [])) == 0
      ]) && alltrue([
      for rule in aws_security_group_rule.data_ingress_from_app :
      rule.source_security_group_id == aws_security_group.app.id && length(coalesce(rule.cidr_blocks, [])) == 0
    ])
    error_message = "Application and data ingress must be restricted to their respective upstream security groups."
  }
}
