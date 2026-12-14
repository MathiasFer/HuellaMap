variable "environment" {
  description = "Deployment environment. Must match the environment directory used to run Terraform."
  type        = string

  validation {
    condition     = contains(["qa", "prod"], var.environment)
    error_message = "environment must be one of: qa, prod."
  }
}

variable "aws_region" {
  description = "AWS region used by the provider. Must match the region declared in the environment backend configuration."
  type        = string
  default     = "us-east-1"
}

variable "project_name" {
  description = "Project name used as a prefix for resource naming and tagging"
  type        = string
  default     = "huellamap"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,30}$", var.project_name))
    error_message = "project_name must be lowercase alphanumeric characters with optional hyphens (2 to 31 characters)."
  }
}

variable "expected_account_id" {
  description = "AWS account ID that must match the caller identity before any plan or apply is accepted"
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}$", var.expected_account_id))
    error_message = "expected_account_id must be a 12 digit AWS account ID. Fill it from the account that runs the HM-15 bootstrap."
  }
}

variable "vpc_cidr" {
  description = "IPv4 CIDR block assigned to the VPC"
  type        = string

  validation {
    condition     = can(cidrhost(var.vpc_cidr, 0))
    error_message = "vpc_cidr must be a valid IPv4 CIDR block."
  }
}

variable "public_subnet_cidrs" {
  description = "IPv4 CIDR blocks for the public subnets, one per availability zone"
  type        = list(string)

  validation {
    condition     = alltrue([for cidr in var.public_subnet_cidrs : can(cidrhost(cidr, 0))])
    error_message = "Every public_subnet_cidrs entry must be a valid IPv4 CIDR block."
  }
}

variable "private_subnet_cidrs" {
  description = "IPv4 CIDR blocks for the private subnets, one per availability zone"
  type        = list(string)

  validation {
    condition     = alltrue([for cidr in var.private_subnet_cidrs : can(cidrhost(cidr, 0))])
    error_message = "Every private_subnet_cidrs entry must be a valid IPv4 CIDR block."
  }
}

variable "az_count" {
  description = "Number of availability zones spanned by the public and private subnets"
  type        = number
  default     = 2

  validation {
    condition     = var.az_count >= 2 && var.az_count <= 4
    error_message = "az_count must be between 2 and 4."
  }
}

variable "availability_zones" {
  description = "Explicit availability zone names. When empty the first az_count available zones in the region are selected."
  type        = list(string)
  default     = []
}

variable "enable_s3_gateway_endpoint" {
  description = "Creates a free S3 gateway endpoint so private subnets can reach S3 without NAT"
  type        = bool
  default     = false
}

variable "alb_ingress_cidr_blocks" {
  description = "IPv4 CIDR blocks allowed to reach the load balancer listeners"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "alb_listener_ports" {
  description = "TCP ports exposed by the load balancer listeners"
  type        = list(number)
  default     = [80, 443]
}

variable "app_ports" {
  description = "TCP ports of the application tier, reachable only from the load balancer security group"
  type        = list(number)
  default     = [8080]
}

variable "data_ports" {
  description = "TCP ports of the data tier, reachable only from the application security group"
  type        = list(number)
  default     = [5432, 9200, 9092]
}

variable "app_egress_cidr_blocks" {
  description = "IPv4 CIDR blocks the application tier may reach over HTTPS"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "data_egress_cidr_blocks" {
  description = "IPv4 CIDR blocks the data tier may reach over HTTPS for package repositories, container images and AWS APIs"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "extra_tags" {
  description = "Environment specific tags merged into every resource. Name and Tier tags are managed by the modules."
  type        = map(string)
  default     = {}
}

variable "lb_target_groups" {
  description = "Target groups consumed by the load balancer module, keyed by service name. The supported attributes are documented in modules/load-balancer/variables.tf."
  type        = any

  default = {
    app = {
      port                 = 8080
      health_check_path    = "/"
      health_check_matcher = "200-399"
    }
  }
}

variable "lb_default_target_group_key" {
  description = "Key of the target group used once the load balancer default action becomes forward"
  type        = string
  default     = "app"
}

variable "lb_default_action" {
  description = "Default action of the load balancer listeners. fixed-response returns HTTP 200 while no application targets exist, forward routes traffic to the default target group."
  type        = string
  default     = "fixed-response"

  validation {
    condition     = contains(["fixed-response", "forward"], var.lb_default_action)
    error_message = "lb_default_action must be fixed-response or forward."
  }
}

variable "lb_listener_rules" {
  description = "Load balancer listener rules evaluated before the default action, keyed by rule name. Used for a reverse proxy or per service routing."
  type        = any
  default     = {}
}

variable "lb_https_enabled" {
  description = "Creates the HTTPS listener. Requires lb_certificate_arn once the domain is available."
  type        = bool
  default     = false
}

variable "lb_certificate_arn" {
  description = "ACM certificate ARN used by the HTTPS listener. Empty until the domain is available."
  type        = string
  default     = null
}

variable "lb_enable_deletion_protection" {
  description = "Prevents accidental deletion of the load balancer. Recommended for production only."
  type        = bool
  default     = false
}

variable "lb_idle_timeout" {
  description = "Idle connection timeout of the load balancer in seconds"
  type        = number
  default     = 60

  validation {
    condition     = var.lb_idle_timeout >= 1 && var.lb_idle_timeout <= 4000
    error_message = "lb_idle_timeout must be between 1 and 4000 seconds."
  }
}

variable "ecr_repositories" {
  description = "Container repositories consumed by the ECR module, keyed by service name. The repository name is <project_name>/<key>. The supported attributes are documented in modules/ecr/variables.tf."
  type        = any

  default = {
    identity-service = {}
    reports-service  = {}
    search-service   = {}
  }
}

variable "ecr_untagged_expiration_days" {
  description = "Days after push before untagged images expire. Tagged release images are never expired automatically."
  type        = number
  default     = 14

  validation {
    condition     = var.ecr_untagged_expiration_days >= 1 && var.ecr_untagged_expiration_days <= 3650
    error_message = "ecr_untagged_expiration_days must be between 1 and 3650."
  }
}

variable "ecr_enable_registry_scanning" {
  description = "Applies the account wide BASIC scan-on-push rule. Disable it when custom registry scanning rules must be preserved or when IAM denies ecr:PutRegistryScanningConfiguration."
  type        = bool
  default     = true
}

variable "compute_instance_type" {
  description = "EC2 instance type of the application hosts behind the load balancer"
  type        = string
  default     = "t3.small"

  validation {
    condition     = can(regex("^[a-z0-9]+\\.[a-z0-9]+[a-z0-9-]*$", var.compute_instance_type))
    error_message = "compute_instance_type must be a valid EC2 instance type identifier such as t3.small."
  }
}

variable "compute_ami_id" {
  description = "Optional AMI override. When null the official Amazon Linux 2023 x86_64 AMI is resolved from the public SSM parameter."
  type        = string
  default     = null

  validation {
    condition     = var.compute_ami_id == null || can(regex("^ami-[0-9a-f]{8,17}$", var.compute_ami_id))
    error_message = "compute_ami_id must be null or a valid AMI identifier starting with ami-."
  }
}

variable "compute_min_size" {
  description = "Minimum number of application instances. Set to 0 together with a scaling operation to pause the environment for cost control."
  type        = number
  default     = 1

  validation {
    condition     = var.compute_min_size >= 0 && var.compute_min_size <= 10
    error_message = "compute_min_size must be between 0 and 10."
  }

  validation {
    condition     = var.compute_min_size <= var.compute_desired_capacity && var.compute_desired_capacity <= var.compute_max_size
    error_message = "compute_min_size, compute_desired_capacity and compute_max_size must satisfy min <= desired <= max."
  }
}

variable "compute_desired_capacity" {
  description = "Initial number of application instances. Ignored after creation so the target tracking policy and deliberate scaling operations keep ownership of the value."
  type        = number
  default     = 1

  validation {
    condition     = var.compute_desired_capacity >= 0 && var.compute_desired_capacity <= 10
    error_message = "compute_desired_capacity must be between 0 and 10."
  }
}

variable "compute_max_size" {
  description = "Maximum number of application instances the Auto Scaling Group may grow to"
  type        = number
  default     = 2

  validation {
    condition     = var.compute_max_size >= 1 && var.compute_max_size <= 10
    error_message = "compute_max_size must be between 1 and 10."
  }
}

variable "compute_target_cpu_utilization" {
  description = "Average CPU utilization percent that drives the target tracking scaling policy"
  type        = number
  default     = 65

  validation {
    condition     = var.compute_target_cpu_utilization >= 1 && var.compute_target_cpu_utilization <= 100
    error_message = "compute_target_cpu_utilization must be between 1 and 100."
  }
}

variable "compute_health_check_grace_period" {
  description = "Seconds after launch during which ELB health check failures do not count against the instance"
  type        = number
  default     = 300

  validation {
    condition     = var.compute_health_check_grace_period >= 60 && var.compute_health_check_grace_period <= 3600
    error_message = "compute_health_check_grace_period must be between 60 and 3600 seconds."
  }
}

variable "compute_instance_warmup" {
  description = "Seconds an instance is considered warming up, used by the Auto Scaling Group and by rolling instance refreshes"
  type        = number
  default     = 300

  validation {
    condition     = var.compute_instance_warmup >= 60 && var.compute_instance_warmup <= 3600
    error_message = "compute_instance_warmup must be between 60 and 3600 seconds."
  }
}

variable "compute_root_volume_size" {
  description = "Size of the encrypted gp3 root volume of the application instances in GiB"
  type        = number
  default     = 20

  validation {
    condition     = var.compute_root_volume_size >= 8 && var.compute_root_volume_size <= 100
    error_message = "compute_root_volume_size must be between 8 and 100 GiB."
  }
}

variable "compute_associate_public_ip_address" {
  description = "Assigns a public IPv4 address to the application instances. Required for outbound HTTPS while no NAT gateway exists."
  type        = bool
  default     = true
}

variable "compute_frontend_only" {
  description = "Deploy only the web release on EC2 boot. Use with qa_ecs_require_ec2_fence=false for a fresh ECS/RDS environment."
  type        = bool
  default     = false
}

variable "qa_ecs_require_ec2_fence" {
  description = "Require the historical EC2 activation markers before starting QA ECS writers. Disable only for a fresh ECS/RDS bootstrap without legacy EC2 microservices."
  type        = bool
  default     = true
}

variable "data_private_ip" {
  description = "Stable private IPv4 address assigned to the data EC2 instance inside the public subnet"
  type        = string

  validation {
    condition     = can(regex("^((25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\\.){3}(25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)$", var.data_private_ip)) && !startswith(var.data_private_ip, "127.")
    error_message = "data_private_ip must be a valid IPv4 address that is not part of the loopback range (127.x.x.x)."
  }
}

variable "data_instance_type" {
  description = "EC2 instance type of the dedicated data host"
  type        = string
  default     = "t3.large"
}

variable "data_ami_id" {
  description = "Optional AMI identifier for the data instance. When null the official AL2023 AMI is resolved via SSM."
  type        = string
  default     = null
}

variable "data_instance_profile_name" {
  description = "IAM instance profile attached to the data instance"
  type        = string
  default     = "LabInstanceProfile"
}

variable "data_associate_public_ip_address" {
  description = "Assigns a public IPv4 address to the data instance for outbound HTTPS access"
  type        = bool
  default     = true
}

variable "data_root_volume_size" {
  description = "Size of the encrypted gp3 root volume of the data host in GiB"
  type        = number
  default     = 20
}

variable "data_volume_size" {
  description = "Size of the persistent gp3 data EBS volume in GiB"
  type        = number
  default     = 50
}

variable "data_secret_parameter_prefix" {
  description = "Prefix for SSM Parameter Store credentials. When empty, /huellamap/<environment>/data is derived."
  type        = string
  default     = ""
}

variable "data_postgres_admin_user" {
  description = "PostgreSQL administrative user"
  type        = string
  default     = "huellamap_admin"
}

variable "data_postgres_keycloak_database" {
  description = "Database and role name for Keycloak (Identity Service)"
  type        = string
  default     = "keycloak"
}

variable "data_postgres_reports_database" {
  description = "Database and role name for Reports Service with PostGIS"
  type        = string
  default     = "reports"
}

variable "data_postgres_port" {
  description = "TCP port of the PostgreSQL service"
  type        = number
  default     = 5432
}

variable "data_postgres_memory_limit" {
  description = "Container memory limit for PostgreSQL"
  type        = string
  default     = "1g"
}

variable "data_kafka_port" {
  description = "TCP port of the Apache Kafka broker"
  type        = number
  default     = 9092
}

variable "data_kafka_memory_limit" {
  description = "Container memory limit for Apache Kafka"
  type        = string
  default     = "1536m"
}

variable "data_kafka_log_retention_hours" {
  description = "Log retention in hours for Kafka topics"
  type        = number
  default     = 168
}

variable "data_kafka_log_retention_bytes" {
  description = "Log retention in bytes per partition for Kafka topics"
  type        = number
  default     = 2147483648
}

variable "data_elasticsearch_port" {
  description = "TCP port of the Elasticsearch service"
  type        = number
  default     = 9200
}

variable "data_elasticsearch_heap" {
  description = "JVM heap size for Elasticsearch"
  type        = string
  default     = "1536m"
}

variable "data_elasticsearch_memory_limit" {
  description = "Container memory limit for Elasticsearch"
  type        = string
  default     = "3g"
}

variable "frontend_deploy_principal_arn" {
  description = "ARN of the IAM principal that publishes frontend artifacts from CI (the AWS Academy CI user, e.g. arn:aws:iam::<account>:user/<ci-user>). Null disables the deploy grant; set it before the first frontend publish."
  type        = string
  default     = null

  validation {
    condition     = var.frontend_deploy_principal_arn == null || can(regex("^arn:aws[a-z-]*:iam::[0-9]{12}:(user|role)/.+$", var.frontend_deploy_principal_arn))
    error_message = "frontend_deploy_principal_arn must be null or a full IAM user/role ARN."
  }
}

variable "frontend_read_principal_arns" {
  description = "ARNs of IAM principals granted read-only access to the frontend bucket. The application instances sync the active frontend release through their instance role (AWS Academy LabRole)."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for arn in var.frontend_read_principal_arns : can(regex("^arn:aws[a-z-]*:iam::[0-9]{12}:(user|role)/.+$", arn))])
    error_message = "Every frontend_read_principal_arns entry must be a full IAM user/role ARN."
  }
}
