locals {
  name_prefix = "${var.project_name}-${var.environment}"

  # The SSM parameter value is marked sensitive by the provider, but the
  # resolved AMI identifier is public information.
  ami_id = nonsensitive(coalesce(var.ami_id, try(data.aws_ssm_parameter.ami[0].value, "")))

  secret_parameter_prefix = var.secret_parameter_prefix != "" ? var.secret_parameter_prefix : "/huellamap/${var.environment}/data"

  # Parameter names only. The values are read at runtime by the instance role
  # and never appear in this configuration or in the Terraform state.
  secret_parameters = {
    POSTGRES_ADMIN_PASSWORD = "${local.secret_parameter_prefix}/postgres/admin-password"
    KEYCLOAK_DB_PASSWORD    = "${local.secret_parameter_prefix}/postgres/keycloak-password"
    REPORTS_DB_PASSWORD     = "${local.secret_parameter_prefix}/postgres/reports-password"
    ELASTIC_PASSWORD        = "${local.secret_parameter_prefix}/elasticsearch/password"
    SEARCH_PASSWORD         = "${local.secret_parameter_prefix}/elasticsearch/search-password"
  }

  secret_mapping = join("\n", [for key, parameter in local.secret_parameters : "${key}=${parameter}"])

  compose = templatefile("${path.module}/templates/compose.yaml.tftpl", {
    environment                = var.environment
    private_ip                 = var.private_ip
    postgres_admin_user        = var.postgres_admin_user
    postgres_port              = var.postgres_port
    postgres_memory_limit      = var.postgres_memory_limit
    postgres_keycloak_db       = var.postgres_keycloak_database
    postgres_reports_db        = var.postgres_reports_database
    kafka_port                 = var.kafka_port
    kafka_memory_limit         = var.kafka_memory_limit
    kafka_log_retention_hours  = var.kafka_log_retention_hours
    kafka_log_retention_bytes  = var.kafka_log_retention_bytes
    elasticsearch_port         = var.elasticsearch_port
    elasticsearch_heap         = var.elasticsearch_heap
    elasticsearch_memory_limit = var.elasticsearch_memory_limit
  })

  user_data = templatefile("${path.module}/templates/user-data.sh.tftpl", {
    environment         = var.environment
    aws_region          = var.aws_region
    private_ip          = var.private_ip
    postgres_admin_user = var.postgres_admin_user
    filesystem_label    = var.data_filesystem_label
    data_volume_id      = aws_ebs_volume.this.id
    secret_mapping      = local.secret_mapping
    secret_prefix       = local.secret_parameter_prefix
    fetch_secrets_script = templatefile("${path.module}/templates/fetch-secrets.sh.tftpl", {
      aws_region = var.aws_region
    })
    init_script               = file("${path.module}/templates/init-databases.sh")
    init_elasticsearch_script = file("${path.module}/templates/init-elasticsearch.sh")
    compose                   = local.compose
  })
}

data "aws_ssm_parameter" "ami" {
  count = var.ami_id == null ? 1 : 0

  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

data "aws_iam_instance_profile" "lab" {
  name = var.instance_profile_name
}

data "aws_subnet" "this" {
  id = var.public_subnet_id
}

resource "aws_instance" "this" {
  ami                         = local.ami_id
  instance_type               = var.instance_type
  subnet_id                   = data.aws_subnet.this.id
  associate_public_ip_address = var.associate_public_ip_address
  private_ip                  = var.private_ip
  iam_instance_profile        = data.aws_iam_instance_profile.lab.name

  vpc_security_group_ids = [var.data_security_group_id]

  user_data_base64 = base64gzip(local.user_data)

  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
  }

  credit_specification {
    cpu_credits = "standard"
  }

  root_block_device {
    volume_size           = var.root_volume_size
    volume_type           = "gp3"
    encrypted             = true
    delete_on_termination = true
  }

  tags = merge(var.tags, {
    Name        = "${local.name_prefix}-data"
    Tier        = "data"
    Environment = var.environment
  })

  lifecycle {
    precondition {
      condition     = length(base64gzip(local.user_data)) <= 21848
      error_message = "Compressed EC2 user data must be no larger than 16 KiB before Base64 encoding (21,848 Base64 characters)."
    }

    # The AMI changes frequently in the public SSM parameter. Replacing the
    # data host for a new AMI is a deliberate operation: remove this line,
    # apply, and follow the instance replacement runbook in the stack README.
    ignore_changes = [ami]

    # Never let a configuration mistake terminate the instance in place
    # together with its storage. Replacement is always a conscious step.
    prevent_destroy = true
  }
}

resource "aws_ebs_volume" "this" {
  availability_zone = data.aws_subnet.this.availability_zone
  size              = var.data_volume_size
  type              = "gp3"
  encrypted         = true

  tags = merge(var.tags, {
    Name        = "${local.name_prefix}-data-volume"
    Tier        = "data"
    Environment = var.environment
  })

  lifecycle {
    # Persistent service data must never be destroyed for routine cleanup,
    # cost savings, instance replacement, or EC2 stop/start. Destruction
    # requires a separate, explicit recovery and decommissioning procedure.
    prevent_destroy = true
  }
}

resource "aws_volume_attachment" "this" {
  device_name = "/dev/xvdf"
  volume_id   = aws_ebs_volume.this.id
  instance_id = aws_instance.this.id
}
