variable "storage_broker" {
  description = "Optional two-host private storage broker for the Reports photo prefix."
  type = object({
    ami_id                       = string
    instance_type                = optional(string, "t3.medium")
    subnet_ids                   = optional(list(string))
    certificate_parameter_prefix = optional(string)
    renewer_image                = string
    instance_profile_name        = string
    role_name                    = string
    client_security_group_id     = optional(string)
    associate_public_ip_address  = optional(bool, true)
  })
  default = null

  validation {
    condition = var.storage_broker == null ? true : (
      can(regex("^ami-[0-9a-f]+$", var.storage_broker.ami_id)) &&
      (var.storage_broker.subnet_ids == null || length(var.storage_broker.subnet_ids) == 2)
    )
    error_message = "storage_broker requires an AMI and either two subnets or no explicit subnets."
  }
}

locals {
  storage_broker_renewer_image = var.storage_broker == null ? null : var.storage_broker.renewer_image
  storage_broker_intermediary = var.storage_broker == null ? null : {
    origin            = one(module.storage_broker[*].origin)
    security_group_id = one(module.storage_broker[*].security_group_id)
    renewer_image     = one(module.storage_broker[*].renewer_image)
  }
}

resource "terraform_data" "storage_broker_guard" {
  count = var.storage_broker == null ? 0 : 1

  lifecycle {
    precondition {
      condition = (
        var.photo_bucket_name != null &&
        try(var.reports_ecs_intermediary.mode == "intermediary", false) &&
        try(var.reports_ecs_intermediary.intermediary != null, false) &&
        can(regex("^.+@sha256:[0-9a-f]{64}$", local.storage_broker_renewer_image)) &&
        (var.storage_broker.subnet_ids == null || length(var.storage_broker.subnet_ids) == 2)
      )
      error_message = "The storage broker requires the private photo bucket, the Reports intermediary, two subnets and an immutable renewer image."
    }
  }
}

module "storage_broker" {
  count  = var.storage_broker == null ? 0 : 1
  source = "../../modules/storage-broker"

  name        = "${var.project_name}-${var.environment}-storage-broker"
  environment = var.environment
  account_id  = var.expected_account_id
  region      = var.aws_region
  vpc_id      = module.networking.vpc_id
  vpc_cidr    = var.vpc_cidr
  subnet_ids = (
    var.storage_broker.subnet_ids != null
    ? var.storage_broker.subnet_ids
    : slice(module.networking.public_subnet_ids, 0, 2)
  )
  ami_id        = var.storage_broker.ami_id
  instance_type = var.storage_broker.instance_type
  bucket_name   = var.photo_bucket_name

  instance_profile_name = var.storage_broker.instance_profile_name
  role_name             = var.storage_broker.role_name
  certificate_parameter_prefix = coalesce(
    var.storage_broker.certificate_parameter_prefix,
    "/${var.project_name}/${var.environment}/storage-broker",
  )
  reports_secret_parameter_prefix = "/${var.project_name}/${var.environment}/reports-service/ecs"
  renewer_image                   = local.storage_broker_renewer_image
  client_security_group_id        = var.storage_broker.client_security_group_id
  associate_public_ip_address     = var.storage_broker.associate_public_ip_address
  tags                            = var.extra_tags

  depends_on = [terraform_data.account_guard, terraform_data.clean_ecs_bootstrap, terraform_data.storage_broker_guard]
}
