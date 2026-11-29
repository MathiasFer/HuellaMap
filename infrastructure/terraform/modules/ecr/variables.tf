variable "project_name" {
  description = "Project name used as the repository namespace. Repositories are created as <project_name>/<key>."
  type        = string
  default     = "huellamap"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,30}$", var.project_name))
    error_message = "project_name must be lowercase alphanumeric characters with optional hyphens (2 to 31 characters)."
  }
}

variable "repositories" {
  description = "Container repositories keyed by service name. Each key becomes the repository name <project_name>/<key>. Keys are immutable once images exist because the repositories use immutable tags."
  type = map(object({
    untagged_expiration_days = optional(number)
  }))

  validation {
    condition     = length(var.repositories) > 0
    error_message = "At least one repository must be defined."
  }

  validation {
    condition     = alltrue([for key in keys(var.repositories) : can(regex("^[a-z0-9]+(?:[._-][a-z0-9]+)*$", key))])
    error_message = "repositories keys must follow the ECR name rule: lowercase alphanumeric characters separated by single dots, underscores or hyphens."
  }

  validation {
    condition     = alltrue([for repository in values(var.repositories) : repository.untagged_expiration_days == null || repository.untagged_expiration_days >= 1])
    error_message = "Every untagged_expiration_days override must be at least 1 day or null."
  }
}

variable "untagged_expiration_days" {
  description = "Days after push before untagged images expire. Tagged release images are never expired automatically so deployments and rollbacks stay possible."
  type        = number
  default     = 14

  validation {
    condition     = var.untagged_expiration_days >= 1 && var.untagged_expiration_days <= 3650
    error_message = "untagged_expiration_days must be between 1 and 3650."
  }
}

variable "enable_registry_scanning" {
  description = "Applies the account wide BASIC scan-on-push rule. Disable it when the account already uses custom registry scanning rules that must be preserved, or when the caller is not allowed to perform ecr:PutRegistryScanningConfiguration."
  type        = bool
  default     = true
}

variable "tags" {
  description = "Additional tags merged into every repository. Name, Tier and Service tags are managed by this module."
  type        = map(string)
  default     = {}

  validation {
    condition     = !contains(keys(var.tags), "Name")
    error_message = "The Name tag is managed by this module and must not be set in tags."
  }
}
