# A disposable environment keeps its network, registry, certificate, photo bucket and data volume in the separate state
# of the clean-persistent stack, so this whole stack can be destroyed and rebuilt. Without it (PROD), this stack owns them.
variable "persistent" {
  description = "Output \"persistent\" of the clean-persistent stack. Null when this stack owns those resources."
  type = object({
    vpc_id              = string
    public_subnet_ids   = list(string)
    private_subnet_ids  = list(string)
    ecr_repository_urls = map(string)
    data_volume_id      = string
  })
  default = null
}

locals {
  owned = var.persistent == null ? 1 : 0
  network = {
    vpc_id             = var.persistent == null ? one(module.networking[*].vpc_id) : var.persistent.vpc_id
    public_subnet_ids  = var.persistent == null ? flatten(module.networking[*].public_subnet_ids) : var.persistent.public_subnet_ids
    private_subnet_ids = var.persistent == null ? flatten(module.networking[*].private_subnet_ids) : var.persistent.private_subnet_ids
  }
  repository_urls = var.persistent == null ? merge(module.ecr[*].repository_urls...) : var.persistent.ecr_repository_urls
}

resource "terraform_data" "persistent_guard" {
  count = var.persistent == null ? 0 : 1

  lifecycle {
    precondition {
      condition     = var.environment == "qa"
      error_message = "Only the qa environment can be disposable."
    }
    precondition {
      condition     = length(var.certificate_domains) == 0
      error_message = "The certificate belongs to the clean-persistent stack."
    }
  }
}

moved {
  from = module.networking
  to   = module.networking[0]
}
moved {
  from = module.ecr
  to   = module.ecr[0]
}
