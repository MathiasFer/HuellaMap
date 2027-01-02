variable "data_host" {
  description = "Kafka, Elasticsearch, n8n and webhook proxy. Needs RDS, the prepared n8n database and the generated secrets."
  type = object({
    private_ip            = string
    ami_id                = string
    instance_profile_name = string
    rds_ca_sha256         = string
    n8n_image             = optional(string, "n8nio/n8n:1.123.104@sha256:3d8517236ee23a242d503c8fdddea67f363d0c0127cdda3b872f4770b46347bd")
    instance_type         = optional(string, "t3.large")
    volume_gib            = optional(number, 50)
    # Role that this host assumes, limited to one prefix, to give S3 credentials to the services of HM-68. It also turns
    # on RabbitMQ and MongoDB. In AWS Academy it is LabRole, the role of the host itself.
    messaging_role_arn = optional(string)
  })
  default = null
}

module "data_host" {
  count  = var.data_host == null ? 0 : 1
  source = "../../modules/data-host"

  project_name      = var.project_name
  environment       = var.environment
  region            = var.aws_region
  subnet_id         = local.network.public_subnet_ids[0]
  security_group_id = module.security.data_security_group_id
  # Without a reference to RDS, so both are created at the same time. The host reads the address from SSM (data/database-host).
  config = merge(var.data_host, {
    messaging = var.data_host.messaging_role_arn == null ? null : {
      bucket   = coalesce(var.photo_bucket_name, "missing")
      role_arn = var.data_host.messaging_role_arn
    }
  })
  volume_id = try(var.persistent.data_volume_id, null)
  tags      = var.extra_tags

  depends_on = [terraform_data.account_guard, terraform_data.data_host_guard]
}

resource "terraform_data" "data_host_guard" {
  count = var.data_host == null ? 0 : 1

  lifecycle {
    precondition {
      condition     = var.postgres_rds != null
      error_message = "The data host requires RDS, which stores the n8n database."
    }
    precondition {
      condition     = cidrhost("${var.data_host.private_ip}/${split("/", var.public_subnet_cidrs[0])[1]}", 0) == cidrhost(var.public_subnet_cidrs[0], 0)
      error_message = "The private address of the data host must belong to the first public subnet."
    }
    precondition {
      condition = var.data_host.messaging_role_arn == null ? true : (
        var.photo_bucket_name != null && startswith(var.data_host.messaging_role_arn, "arn:aws:iam::${var.expected_account_id}:role/")
      )
      error_message = "The messaging services need the private bucket and a role of the same account."
    }
  }
}

output "data_host" {
  description = "Values for projection_ecs, and the instance to open the n8n editor through Session Manager."
  value = var.data_host == null ? null : {
    instance_id          = one(module.data_host[*].instance_id)
    kafka_bootstrap      = "${var.data_host.private_ip}:9094"
    elasticsearch_url    = "https://${var.data_host.private_ip}:9200"
    elasticsearch_user   = "huellamap_search"
    n8n_webhook_url      = "https://${var.data_host.private_ip}:8443/webhook/huellamap-report"
    parameter_arn_prefix = "arn:aws:ssm:${var.aws_region}:${var.expected_account_id}:parameter/${var.project_name}/${var.environment}"
  }
}
