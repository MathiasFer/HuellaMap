output "origin" {
  description = "Private mTLS origin consumed by the Reports intermediary adapter."
  value       = "https://${aws_lb.this.dns_name}:8443"
}

output "security_group_id" {
  description = "NLB security group that the Reports task may reach on 8443."
  value       = aws_security_group.nlb.id
}

output "nlb_dns_name" {
  value = aws_lb.this.dns_name
}

output "renewer_image" {
  description = "Immutable image used by the Reports certificate renewer sidecar."
  value       = var.renewer_image
}

output "certificate_parameter_prefix" {
  value = var.certificate_parameter_prefix
}

output "reports_secrets" {
  description = "SSM parameter ARNs published by the primary broker for the Reports task."
  value = {
    for name in ["BROKER_CLIENT_P12", "BROKER_STORE_PASSWORD", "BROKER_SERVER_CA", "BROKER_RENEWAL_CA"] :
    name => "arn:${var.partition}:ssm:${var.region}:${var.account_id}:parameter${local.reports_secret_prefix}/${name}"
  }
}

output "instance_ids" {
  value = { for role, instance in aws_instance.this : role => instance.id }
}
