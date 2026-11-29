variable "project_name" {
  description = "Project name used as a prefix for resource naming"
  type        = string
  default     = "huellamap"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,30}$", var.project_name))
    error_message = "project_name must be lowercase alphanumeric characters with optional hyphens (2 to 31 characters)."
  }
}

variable "environment" {
  description = "Deployment environment identifier used for naming, tagging and secret parameter paths"
  type        = string

  validation {
    condition     = contains(["qa", "prod"], var.environment)
    error_message = "environment must be one of: qa, prod."
  }
}

variable "aws_region" {
  description = "AWS region passed to the user data and secret scripts"
  type        = string
  default     = "us-east-1"
}

variable "public_subnet_id" {
  description = "Public subnet that hosts the data instance. Public placement is required for outbound HTTPS while no NAT gateway exists. Applications always connect through the private IP address."
  type        = string

  validation {
    condition     = length(var.public_subnet_id) > 0
    error_message = "public_subnet_id must not be empty."
  }
}

variable "data_security_group_id" {
  description = "Security group attached to the data instance. It must allow inbound ports 5432, 9092 and 9200 from the application security group and outbound HTTPS to the internet."
  type        = string

  validation {
    condition     = length(var.data_security_group_id) > 0
    error_message = "data_security_group_id must not be empty."
  }
}

variable "private_ip" {
  description = "Stable private IPv4 address of the data instance inside the public subnet. It is the stable service endpoint advertised to the application tier and must not collide with dynamically assigned addresses."
  type        = string

  validation {
    condition     = can(regex("^((25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\\.){3}(25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)$", var.private_ip)) && !startswith(var.private_ip, "127.")
    error_message = "private_ip must be a valid IPv4 address that is not part of the loopback range (127.x.x.x)."
  }
}

variable "instance_type" {
  description = "EC2 instance type of the data host. The default t3.large provides two vCPUs and 8 GiB of memory for PostgreSQL, Kafka and Elasticsearch."
  type        = string
  default     = "t3.large"

  validation {
    condition     = can(regex("^[a-z0-9]+\\.[a-z0-9]+[a-z0-9-]*$", var.instance_type))
    error_message = "instance_type must be a valid EC2 instance type identifier such as t3.large."
  }
}

variable "ami_id" {
  description = "Optional AMI identifier. When null the official Amazon Linux 2023 x86_64 AMI is resolved from the public SSM parameter."
  type        = string
  default     = null

  validation {
    condition     = var.ami_id == null || can(regex("^ami-[0-9a-f]{8,17}$", var.ami_id))
    error_message = "ami_id must be null or a valid AMI identifier starting with ami-."
  }
}

variable "instance_profile_name" {
  description = "IAM instance profile attached to the data instance. AWS Academy provides LabInstanceProfile with the SSM core, SSM parameter read and ECR read policies."
  type        = string
  default     = "LabInstanceProfile"

  validation {
    condition     = length(var.instance_profile_name) > 0
    error_message = "instance_profile_name must not be empty."
  }
}

variable "associate_public_ip_address" {
  description = "Assigns a public IPv4 address to the data instance. Required for outbound HTTPS while no NAT gateway exists. Inbound data ports stay closed to the internet through the data security group."
  type        = bool
  default     = true
}

variable "root_volume_size" {
  description = "Size of the encrypted gp3 root volume in GiB"
  type        = number
  default     = 20

  validation {
    condition     = var.root_volume_size >= 8 && var.root_volume_size <= 100
    error_message = "root_volume_size must be between 8 and 100 GiB."
  }
}

variable "data_volume_size" {
  description = "Size of the separate encrypted gp3 persistent data volume in GiB. The volume carries a prevent_destroy lifecycle and outlives instance replacements."
  type        = number
  default     = 50

  validation {
    condition     = var.data_volume_size >= 20 && var.data_volume_size <= 16384
    error_message = "data_volume_size must be between 20 and 16384 GiB."
  }
}

variable "data_filesystem_label" {
  description = "XFS filesystem label for the persistent data volume; Linux filesystem labels are limited to 12 ASCII characters."
  type        = string
  default     = "hm-data"

  validation {
    condition     = can(regex("^[A-Za-z0-9._-]{1,12}$", var.data_filesystem_label))
    error_message = "data_filesystem_label must contain 1 to 12 ASCII letters, digits, dots, underscores or hyphens."
  }
}

variable "secret_parameter_prefix" {
  description = "Prefix of the SSM SecureString parameters that hold the data service credentials. Empty derives /huellamap/<environment>/data."
  type        = string
  default     = ""

  validation {
    condition     = var.secret_parameter_prefix == "" || can(regex("^/[a-z0-9/-]+$", var.secret_parameter_prefix))
    error_message = "secret_parameter_prefix must be empty or an absolute SSM path of lowercase letters, digits and hyphens."
  }
}

variable "postgres_admin_user" {
  description = "PostgreSQL superuser that owns the database initialization"
  type        = string
  default     = "huellamap_admin"

  validation {
    condition     = can(regex("^[a-z][a-z0-9_]{2,31}$", var.postgres_admin_user))
    error_message = "postgres_admin_user must be a lowercase PostgreSQL identifier of 3 to 32 characters."
  }
}

variable "postgres_keycloak_database" {
  description = "Logical PostgreSQL database and role used by the Identity Service (Keycloak)"
  type        = string
  default     = "keycloak"

  validation {
    condition     = can(regex("^[a-z][a-z0-9_]{2,31}$", var.postgres_keycloak_database))
    error_message = "postgres_keycloak_database must be a lowercase PostgreSQL identifier of 3 to 32 characters."
  }
}

variable "postgres_reports_database" {
  description = "Logical PostgreSQL database and role used by the Reports Service. PostGIS is enabled in this database."
  type        = string
  default     = "reports"

  validation {
    condition     = can(regex("^[a-z][a-z0-9_]{2,31}$", var.postgres_reports_database))
    error_message = "postgres_reports_database must be a lowercase PostgreSQL identifier of 3 to 32 characters."
  }
}

variable "postgres_port" {
  description = "TCP port published by PostgreSQL on the stable private endpoint"
  type        = number
  default     = 5432

  validation {
    condition     = var.postgres_port >= 1024 && var.postgres_port <= 65535
    error_message = "postgres_port must be between 1024 and 65535."
  }
}

variable "kafka_port" {
  description = "TCP port published by the single-node Kafka broker on the stable private endpoint"
  type        = number
  default     = 9092

  validation {
    condition     = var.kafka_port >= 1024 && var.kafka_port <= 65535
    error_message = "kafka_port must be between 1024 and 65535."
  }
}

variable "kafka_log_retention_hours" {
  description = "Kafka log retention in hours. Limits disk growth of the single-node broker."
  type        = number
  default     = 168

  validation {
    condition     = var.kafka_log_retention_hours >= 1 && var.kafka_log_retention_hours <= 8760
    error_message = "kafka_log_retention_hours must be between 1 and 8760."
  }
}

variable "kafka_log_retention_bytes" {
  description = "Kafka log retention in bytes per partition. -1 disables the size based retention."
  type        = number
  default     = 2147483648

  validation {
    condition     = var.kafka_log_retention_bytes == -1 || var.kafka_log_retention_bytes >= 67108864
    error_message = "kafka_log_retention_bytes must be -1 or at least 67108864 (64 MiB)."
  }
}

variable "elasticsearch_port" {
  description = "TCP port published by Elasticsearch on the stable private endpoint"
  type        = number
  default     = 9200

  validation {
    condition     = var.elasticsearch_port >= 1024 && var.elasticsearch_port <= 65535
    error_message = "elasticsearch_port must be between 1024 and 65535."
  }
}

variable "elasticsearch_heap" {
  description = "JVM heap size of the Elasticsearch container. Keep it at or below half of the container memory limit."
  type        = string
  default     = "1536m"

  validation {
    condition     = can(regex("^[0-9]+(m|g)$", var.elasticsearch_heap))
    error_message = "elasticsearch_heap must be a JVM size such as 1536m or 2g."
  }
}

variable "elasticsearch_memory_limit" {
  description = "Container memory limit of Elasticsearch. The JVM heap must stay below this value."
  type        = string
  default     = "3g"

  validation {
    condition     = can(regex("^[0-9]+(m|g)$", var.elasticsearch_memory_limit))
    error_message = "elasticsearch_memory_limit must be a Docker memory size such as 3g."
  }
}

variable "kafka_memory_limit" {
  description = "Container memory limit of the Kafka broker"
  type        = string
  default     = "1536m"

  validation {
    condition     = can(regex("^[0-9]+(m|g)$", var.kafka_memory_limit))
    error_message = "kafka_memory_limit must be a Docker memory size such as 1536m."
  }
}

variable "postgres_memory_limit" {
  description = "Container memory limit of PostgreSQL"
  type        = string
  default     = "1g"

  validation {
    condition     = can(regex("^[0-9]+(m|g)$", var.postgres_memory_limit))
    error_message = "postgres_memory_limit must be a Docker memory size such as 1g."
  }
}

variable "tags" {
  description = "Additional tags merged into every resource. Name, Tier and Environment tags are managed by this module."
  type        = map(string)
  default     = {}

  validation {
    condition     = !contains(keys(var.tags), "Name")
    error_message = "The Name tag is managed by this module and must not be set in tags."
  }
}
