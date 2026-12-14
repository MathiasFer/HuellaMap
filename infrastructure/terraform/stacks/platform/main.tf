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
  data_egress_cidr_blocks = var.data_egress_cidr_blocks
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
  target_group_arns     = concat([module.load_balancer.target_group_arn], module.reports_http_api[*].target_group_arn)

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
  frontend_only               = var.compute_frontend_only

  tags = merge(var.extra_tags, {
    Ticket = "HM-20"
  })
}

module "data" {
  source = "../../modules/data"

  project_name     = var.project_name
  environment      = var.environment
  aws_region       = var.aws_region
  public_subnet_id = module.networking.public_subnet_ids[0]

  data_security_group_id = module.security.data_security_group_id
  private_ip             = var.data_private_ip

  instance_type               = var.data_instance_type
  ami_id                      = var.data_ami_id
  instance_profile_name       = var.data_instance_profile_name
  associate_public_ip_address = var.data_associate_public_ip_address
  root_volume_size            = var.data_root_volume_size
  data_volume_size            = var.data_volume_size
  secret_parameter_prefix     = var.data_secret_parameter_prefix

  postgres_admin_user        = var.data_postgres_admin_user
  postgres_keycloak_database = var.data_postgres_keycloak_database
  postgres_reports_database  = var.data_postgres_reports_database
  postgres_port              = var.data_postgres_port
  postgres_memory_limit      = var.data_postgres_memory_limit

  kafka_port                = var.data_kafka_port
  kafka_memory_limit        = var.data_kafka_memory_limit
  kafka_log_retention_hours = var.data_kafka_log_retention_hours
  kafka_log_retention_bytes = var.data_kafka_log_retention_bytes

  elasticsearch_port         = var.data_elasticsearch_port
  elasticsearch_heap         = var.data_elasticsearch_heap
  elasticsearch_memory_limit = var.data_elasticsearch_memory_limit

  tags = merge(var.extra_tags, {
    Ticket = "HM-21"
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

module "frontend_s3" {
  source = "../../modules/frontend-s3"

  project_name = var.project_name
  environment  = var.environment
  tags         = var.extra_tags

  # CI publishes frontend release objects with this principal; application
  # instances sync them read-only through their instance role (LabRole).
  deploy_principal_arn = var.frontend_deploy_principal_arn
  read_principal_arns  = var.frontend_read_principal_arns
}
