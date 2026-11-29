locals {
  name_prefix = "${var.project_name}-${var.environment}"

  # The SSM parameter value is marked sensitive by the provider, but the
  # resolved AMI identifier is public information.
  ami_id = nonsensitive(coalesce(var.ami_id, try(data.aws_ssm_parameter.ami[0].value, "")))
}

data "aws_ssm_parameter" "ami" {
  count = var.ami_id == null ? 1 : 0

  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

data "aws_iam_instance_profile" "lab" {
  name = var.instance_profile_name
}

resource "aws_launch_template" "this" {
  name_prefix = "${local.name_prefix}-lt-"

  image_id      = local.ami_id
  instance_type = var.instance_type
  user_data = base64encode(templatefile("${path.module}/templates/user-data.sh.tftpl", {
    environment = var.environment
    aws_region  = var.aws_region
  }))

  update_default_version = true

  iam_instance_profile {
    arn = data.aws_iam_instance_profile.lab.arn
  }

  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
  }

  credit_specification {
    cpu_credits = "standard"
  }

  block_device_mappings {
    device_name = "/dev/xvda"

    ebs {
      volume_size           = var.root_volume_size
      volume_type           = "gp3"
      encrypted             = true
      delete_on_termination = true
    }
  }

  network_interfaces {
    device_index                = 0
    associate_public_ip_address = var.associate_public_ip_address
    security_groups             = [var.app_security_group_id]
    delete_on_termination       = true
  }

  monitoring {
    enabled = false
  }

  tag_specifications {
    resource_type = "instance"

    tags = merge(var.tags, {
      Name        = "${local.name_prefix}-app"
      Tier        = "application"
      Environment = var.environment
    })
  }

  tag_specifications {
    resource_type = "volume"

    tags = merge(var.tags, {
      Name        = "${local.name_prefix}-app"
      Tier        = "application"
      Environment = var.environment
    })
  }

  tags = merge(var.tags, {
    Name = "${local.name_prefix}-lt"
    Tier = "application"
  })

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_autoscaling_group" "this" {
  name = "${local.name_prefix}-asg"

  min_size                  = var.min_size
  max_size                  = var.max_size
  desired_capacity          = var.desired_capacity
  vpc_zone_identifier       = var.public_subnet_ids
  health_check_type         = "ELB"
  health_check_grace_period = var.health_check_grace_period
  target_group_arns         = var.target_group_arns
  default_instance_warmup   = var.instance_warmup
  wait_for_capacity_timeout = "0s"
  force_delete              = false

  launch_template {
    id      = aws_launch_template.this.id
    version = aws_launch_template.this.latest_version
  }

  instance_refresh {
    strategy = "Rolling"

    preferences {
      min_healthy_percentage = 50
      instance_warmup        = var.instance_warmup
      auto_rollback          = true
    }
  }

  lifecycle {
    ignore_changes = [desired_capacity]
  }
}

resource "aws_autoscaling_policy" "cpu_target_tracking" {
  name                      = "${local.name_prefix}-cpu-target-tracking"
  autoscaling_group_name    = aws_autoscaling_group.this.name
  policy_type               = "TargetTrackingScaling"
  estimated_instance_warmup = var.instance_warmup

  target_tracking_configuration {
    target_value     = var.target_cpu_utilization
    disable_scale_in = false

    predefined_metric_specification {
      predefined_metric_type = "ASGAverageCPUUtilization"
    }
  }
}
