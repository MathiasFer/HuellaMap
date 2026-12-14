variable "release_images" {
  description = "Approved immutable release digests, supplied by the manifest-driven plan."
  type        = map(string)
  default     = {}

  validation {
    condition = (toset(keys(var.release_images)) == toset(concat(
      var.identity_ecs == null ? [] : ["identity-service"],
      var.reports_ecs_intermediary == null ? [] : ["reports-service"],
      [for service in keys(var.projection_ecs) : "${service}-service"]
      ))) && alltrue([
      for name, digest in var.release_images :
      contains(["identity-service", "reports-service", "search-service", "analytics-service"], name) &&
      can(regex("^sha256:[a-f0-9]{64}$", digest))
    ])
    error_message = "Supply approved immutable digests for all configured services."
  }
}
