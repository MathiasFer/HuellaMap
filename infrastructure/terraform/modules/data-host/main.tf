# One host with Kafka, Elasticsearch, n8n and the webhook proxy (infrastructure/data-host). The data and the
# certificates are in a separate volume, so the host can be replaced.
locals {
  volume_id = var.volume_id != null ? var.volume_id : one(aws_ebs_volume.this[*].id)

  name  = "${var.project_name}-${var.environment}-data"
  files = "${path.module}/../../../data-host"
  user_data = templatefile("${path.module}/user-data.sh.tftpl", {
    volume_id = local.volume_id
    files = { for name, content in {
      "compose.yaml"  = file("${local.files}/compose.yaml")
      "nginx.conf"    = file("${local.files}/nginx.conf")
      "data-host.sh"  = file("${local.files}/data-host.sh")
      "n8n.yaml"      = file("${path.module}/../../../../automation/n8n/compose.yaml")
      "workflow.json" = file("${path.module}/../../../../automation/n8n/huellamap-report-webhook.json")
      "host.env"      = <<-ENV
        PROJECT=${var.project_name}
        ENVIRONMENT=${var.environment}
        AWS_REGION=${var.region}
        PRIVATE_IP=${var.config.private_ip}
        DATA_DIR=/mnt/huellamap-data
        N8N_IMAGE=${var.config.n8n_image}
        N8N_DB_HOST=${var.rds_host}
        N8N_DB_CA_SHA256=${var.config.rds_ca_sha256}
      ENV
    } : name => trimsuffix(replace(content, "\r\n", "\n"), "\n") }
  })
}

data "aws_subnet" "this" {
  id = var.subnet_id
}

resource "aws_ebs_volume" "this" {
  count             = var.volume_id == null ? 1 : 0
  availability_zone = data.aws_subnet.this.availability_zone
  size              = var.config.volume_gib
  type              = "gp3"
  encrypted         = true
  tags              = merge(var.tags, { Name = local.name })

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_instance" "this" {
  ami                         = var.config.ami_id
  instance_type               = var.config.instance_type
  subnet_id                   = var.subnet_id
  private_ip                  = var.config.private_ip
  associate_public_ip_address = true
  vpc_security_group_ids      = [var.security_group_id]
  iam_instance_profile        = var.config.instance_profile_name
  user_data_base64            = base64gzip(local.user_data)
  user_data_replace_on_change = true
  tags                        = merge(var.tags, { Name = local.name })

  # One hop: the containers cannot reach the instance credentials.
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  root_block_device {
    volume_size           = 30
    volume_type           = "gp3"
    encrypted             = true
    delete_on_termination = true
  }

  lifecycle {
    precondition {
      condition     = length(base64gzip(local.user_data)) <= 21848
      error_message = "EC2 user data is limited to 16 KiB."
    }
  }
}

resource "aws_volume_attachment" "this" {
  device_name                    = "/dev/xvdf"
  volume_id                      = local.volume_id
  instance_id                    = aws_instance.this.id
  stop_instance_before_detaching = true
}

output "instance_id" {
  value = aws_instance.this.id
}
