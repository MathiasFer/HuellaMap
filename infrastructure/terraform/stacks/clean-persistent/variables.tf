variable "project_name" {
  type    = string
  default = "huellamap"
}
variable "environment" {
  description = "Only QA is disposable. PROD keeps every resource in clean-platform."
  type        = string
  validation {
    condition     = var.environment == "qa"
    error_message = "Only the qa environment has separate persistent resources."
  }
}
variable "aws_region" {
  type    = string
  default = "us-east-1"
}
variable "expected_account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.expected_account_id))
    error_message = "expected_account_id must be a 12 digit AWS account ID."
  }
}
variable "vpc_cidr" {
  type = string
}
variable "public_subnet_cidrs" {
  type = list(string)
}
variable "private_subnet_cidrs" {
  type = list(string)
}
variable "repositories" {
  type    = set(string)
  default = ["identity-service", "reports-service", "search-service", "analytics-service", "storage-renewer", "web"]
}
variable "integration_repositories" {
  description = "Registries of the services of HM-68. Names can be added, never removed."
  type        = set(string)
  default     = []
  validation {
    condition = length(setsubtract(var.integration_repositories, [
      "map-service", "organization-service", "scraper-service", "enrichment-service", "deduplication-service", "scraper-image-lambda"
    ])) == 0
    error_message = "Unknown service."
  }
}
variable "certificate_domains" {
  description = "Public host names. The first one is the main name."
  type        = list(string)
  validation {
    condition = length(var.certificate_domains) > 0 && length(distinct(var.certificate_domains)) == length(var.certificate_domains) && alltrue([
      for domain in var.certificate_domains : can(regex("^([a-z0-9]([a-z0-9-]*[a-z0-9])?[.])+[a-z]{2,}$", domain))
    ])
    error_message = "Use distinct lowercase host names without wildcards."
  }
}
variable "photo_bucket_name" {
  type = string
}
variable "data_volume" {
  description = "Volume of the data host. snapshot_id is only used to create it again from a verified backup."
  type = object({
    gib         = optional(number, 50)
    snapshot_id = optional(string)
  })
  default = {}
}
