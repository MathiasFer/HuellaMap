variable "release_images" {
  description = "Approved immutable release digests, supplied by the manifest-driven plan."
  type        = map(string)
  default     = {}

  validation {
    # Compared as text: two empty sets of different types are not equal, and the first phase has no services.
    condition = (join(",", sort(keys(var.release_images))) == join(",", sort(concat(
      var.identity_ecs == null ? [] : ["identity-service"],
      var.reports_ecs_intermediary == null ? [] : ["reports-service"],
      var.web_ecs == null ? [] : ["web"],
      [for service in keys(var.projection_ecs) : "${service}-service"]
      )))) && alltrue([
      for name, digest in var.release_images :
      contains(["identity-service", "reports-service", "search-service", "analytics-service", "web"], name) &&
      can(regex("^sha256:[a-f0-9]{64}$", digest))
    ])
    error_message = "Supply approved immutable digests for all configured services."
  }
}
