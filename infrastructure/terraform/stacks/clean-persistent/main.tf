# Resources of a disposable environment that survive its teardown: network, registry, public certificate, protection of
# the photo bucket and the volume with Kafka, Elasticsearch and their certificates. They cost little or nothing while
# the environment is down. Everything else belongs to clean-platform, which receives these through its "persistent"
# variable. The two stacks have separate states, and nothing runs a destroy here.
# No depends_on in the modules: a pending guard would hide their availability zones and replace the subnets.
module "networking" {
  source = "../../modules/networking"

  project_name         = var.project_name
  environment          = var.environment
  region               = var.aws_region
  vpc_cidr             = var.vpc_cidr
  public_subnet_cidrs  = var.public_subnet_cidrs
  private_subnet_cidrs = var.private_subnet_cidrs
}

module "ecr" {
  source = "../../modules/ecr"

  project_name = var.project_name
  repositories = { for name in var.repositories : name => {} }
}

# Registries of the services of HM-68. A separate module, because the protection below is replaced, and therefore refused, when
# the list of the first one changes.
module "integration_ecr" {
  count  = length(var.integration_repositories) == 0 ? 0 : 1
  source = "../../modules/ecr"

  project_name = var.project_name
  repositories = { for name in var.integration_repositories : name => {} }
}

resource "terraform_data" "protected_registry" {
  for_each         = merge(module.integration_ecr[*].repository_arns...)
  triggers_replace = each.value

  lifecycle {
    prevent_destroy = true
  }
}

# DNS is outside the account: the records of certificate_dns_records must be published before ACM issues it.
resource "aws_acm_certificate" "public" {
  count             = 1
  domain_name       = var.certificate_domains[0]
  validation_method = "DNS"

  subject_alternative_names = slice(var.certificate_domains, 1, length(var.certificate_domains))

  lifecycle {
    create_before_destroy = true
  }

  depends_on = [terraform_data.account_guard]
}

resource "aws_ebs_volume" "data" {
  availability_zone = module.networking.availability_zones[0]
  size              = var.data_volume.gib
  snapshot_id       = var.data_volume.snapshot_id
  type              = "gp3"
  encrypted         = true
  tags              = { Name = "${var.project_name}-${var.environment}-data" }

  lifecycle {
    prevent_destroy = true
    # The snapshot only matters when the volume is created again.
    ignore_changes = [snapshot_id]
  }
}

# Modules cannot carry prevent_destroy, so any plan that deletes or replaces these resources fails here.
resource "terraform_data" "protected" {
  triggers_replace = {
    vpc          = module.networking.vpc_id
    subnets      = concat(module.networking.public_subnet_ids, module.networking.private_subnet_ids)
    repositories = module.ecr.repository_arns
    certificate  = aws_acm_certificate.public[0].arn
  }

  lifecycle {
    prevent_destroy = true
  }
}
