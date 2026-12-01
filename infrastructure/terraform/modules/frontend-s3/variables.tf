variable "project_name" {
  description = "Project name used as a prefix for the bucket name"
  type        = string
  default     = "huellamap"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,30}$", var.project_name))
    error_message = "project_name must be lowercase alphanumeric characters with optional hyphens (2 to 31 characters)."
  }
}

variable "environment" {
  description = "Deployment environment identifier used in the bucket name"
  type        = string

  validation {
    condition     = contains(["qa", "prod"], var.environment)
    error_message = "environment must be one of: qa, prod."
  }
}

variable "deploy_principal_arn" {
  description = "ARN of the IAM principal that publishes frontend artifacts from CI (the AWS Academy CI user). Null disables the deploy grant; set it before the first frontend publish so CI can write release objects."
  type        = string
  default     = null

  validation {
    condition     = var.deploy_principal_arn == null || can(regex("^arn:aws[a-z-]*:iam::[0-9]{12}:(user|role)/.+$", var.deploy_principal_arn))
    error_message = "deploy_principal_arn must be null or a full IAM user/role ARN."
  }
}

variable "read_principal_arns" {
  description = "ARNs of IAM principals granted read-only access to the frontend bucket. The application instances sync the active frontend release through their instance role (AWS Academy LabRole)."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for arn in var.read_principal_arns : can(regex("^arn:aws[a-z-]*:iam::[0-9]{12}:(user|role)/.+$", arn))])
    error_message = "Every read_principal_arns entry must be a full IAM user/role ARN."
  }
}

variable "tags" {
  description = "Additional tags merged into every resource. Name and Tier tags are managed by this module."
  type        = map(string)
  default     = {}

  validation {
    condition     = !contains(keys(var.tags), "Name")
    error_message = "The Name tag is managed by this module and must not be set in tags."
  }
}
