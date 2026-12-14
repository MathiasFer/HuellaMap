variable "qa_release_images" {
  description = "Approved immutable QA release digests, supplied by the manifest-driven plan."
  type        = map(string)
  default     = {}

  validation {
    condition = (!var.qa_require_release_images || var.environment != "qa" || toset(keys(var.qa_release_images)) == toset(concat(
      var.identity_qa_ecs == null ? [] : ["identity-service"],
      var.reports_ecs_intermediary == null ? [] : ["reports-service"],
      [for service in keys(var.projection_ecs) : "${service}-service"]
      ))) && alltrue([
      for name, digest in var.qa_release_images :
      contains(["identity-service", "reports-service", "search-service", "analytics-service"], name) &&
      can(regex("^sha256:[a-f0-9]{64}$", digest))
    ])
    error_message = "Supply approved immutable digests for all configured QA services when manifest inputs are required."
  }
}


variable "qa_require_release_images" {
  description = "Fail closed on missing manifest digests once all canonical QA plan entry points supply them."
  type        = bool
  default     = false
}
