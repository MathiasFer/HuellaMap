module "networking" {
  source = "../../modules/networking"

  project_name               = var.project_name
  environment                = var.environment
  region                     = var.aws_region
  vpc_cidr                   = var.vpc_cidr
  public_subnet_cidrs        = var.public_subnet_cidrs
  private_subnet_cidrs       = var.private_subnet_cidrs
  availability_zones         = var.availability_zones
  az_count                   = var.az_count
  enable_s3_gateway_endpoint = var.enable_s3_gateway_endpoint
  tags                       = var.extra_tags
}

module "security" {
  source = "../../modules/security"

  project_name            = var.project_name
  environment             = var.environment
  vpc_id                  = module.networking.vpc_id
  alb_ingress_cidr_blocks = var.alb_ingress_cidr_blocks
  alb_listener_ports      = var.alb_listener_ports
  app_ports               = var.app_ports
  data_ports              = var.data_ports
  app_egress_cidr_blocks  = var.app_egress_cidr_blocks
  tags                    = var.extra_tags
}
