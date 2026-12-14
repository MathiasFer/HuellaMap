# Public certificate. DNS is outside the account, so it takes two applies: create the certificate, publish
# the records of the certificate_dns_records output, and set lb_certificate_arn once ACM shows it as issued.
variable "certificate_domains" {
  description = "Public host names of the environment. The first one is the main name. Empty when the certificate already exists."
  type        = list(string)
  default     = []
  validation {
    condition = length(distinct(var.certificate_domains)) == length(var.certificate_domains) && alltrue([
      for domain in var.certificate_domains : can(regex("^([a-z0-9]([a-z0-9-]*[a-z0-9])?[.])+[a-z]{2,}$", domain))
    ])
    error_message = "Use distinct lowercase host names without wildcards."
  }
}

resource "aws_acm_certificate" "public" {
  count                     = length(var.certificate_domains) > 0 ? 1 : 0
  domain_name               = var.certificate_domains[0]
  subject_alternative_names = slice(var.certificate_domains, 1, length(var.certificate_domains))
  validation_method         = "DNS"
  tags                      = var.extra_tags

  lifecycle {
    create_before_destroy = true
  }

  depends_on = [terraform_data.account_guard]
}

output "certificate_arn" {
  value = one(aws_acm_certificate.public[*].arn)
}
output "certificate_dns_records" {
  description = "Records to publish in the external DNS so that ACM can issue and renew the certificate."
  value = flatten([for certificate in aws_acm_certificate.public : [
    for option in certificate.domain_validation_options : {
      name  = option.resource_record_name
      type  = option.resource_record_type
      value = option.resource_record_value
    }
  ]])
}
