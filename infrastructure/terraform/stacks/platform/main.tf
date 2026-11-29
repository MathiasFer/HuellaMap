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

module "ecr" {
  source = "../../modules/ecr"

  project_name             = var.project_name
  repositories             = var.ecr_repositories
  untagged_expiration_days = var.ecr_untagged_expiration_days
  enable_registry_scanning = var.ecr_enable_registry_scanning
  tags                     = var.extra_tags
}

module "compute" {
  source = "../../modules/compute"

  project_name      = var.project_name
  environment       = var.environment
  aws_region        = var.aws_region
  public_subnet_ids = module.networking.public_subnet_ids

  app_security_group_id = module.security.app_security_group_id
  target_group_arns     = [module.load_balancer.target_group_arn]

  instance_type               = var.compute_instance_type
  ami_id                      = var.compute_ami_id
  min_size                    = var.compute_min_size
  desired_capacity            = var.compute_desired_capacity
  max_size                    = var.compute_max_size
  target_cpu_utilization      = var.compute_target_cpu_utilization
  health_check_grace_period   = var.compute_health_check_grace_period
  instance_warmup             = var.compute_instance_warmup
  root_volume_size            = var.compute_root_volume_size
  associate_public_ip_address = var.compute_associate_public_ip_address

  tags = merge(var.extra_tags, {
    Ticket = "HM-20"
  })
}

module "load_balancer" {
  source = "../../modules/load-balancer"

  project_name               = var.project_name
  environment                = var.environment
  vpc_id                     = module.networking.vpc_id
  public_subnet_ids          = module.networking.public_subnet_ids
  alb_security_group_id      = module.security.alb_security_group_id
  target_groups              = var.lb_target_groups
  default_target_group_key   = var.lb_default_target_group_key
  default_action             = var.lb_default_action
  listener_rules             = var.lb_listener_rules
  https_enabled              = var.lb_https_enabled
  certificate_arn            = var.lb_certificate_arn
  enable_deletion_protection = var.lb_enable_deletion_protection
  idle_timeout               = var.lb_idle_timeout
  tags                       = var.extra_tags
}
