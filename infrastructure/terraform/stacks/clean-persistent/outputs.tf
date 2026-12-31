output "persistent" {
  description = "Value of the persistent variable of clean-platform."
  value = {
    vpc_id              = module.networking.vpc_id
    public_subnet_ids   = module.networking.public_subnet_ids
    private_subnet_ids  = module.networking.private_subnet_ids
    ecr_repository_urls = merge(module.ecr.repository_urls, module.integration_ecr[*].repository_urls...)
    data_volume_id      = aws_ebs_volume.data.id
  }
}
output "certificate_arn" {
  value = aws_acm_certificate.public[0].arn
}
output "certificate_dns_records" {
  description = "Records to publish in the external DNS so that ACM can issue and renew the certificate."
  value = [for option in aws_acm_certificate.public[0].domain_validation_options : {
    name  = option.resource_record_name
    type  = option.resource_record_type
    value = option.resource_record_value
  }]
}
