locals {
  intermediary = var.config.mode == "intermediary"
  synthetic    = var.config.mode == "synthetic"
  port         = 8080
  role_path    = "arn:aws:iam::${var.account_id}:role/"
  lab_role     = "${local.role_path}LabRole"
  ssm_path     = "arn:aws:ssm:${var.region}:${var.account_id}:parameter/${var.project_name}/${var.environment}/reports-service/ecs/"
  secret_names = toset([
    "REPORTS_DB_PASSWORD", "GROQ_API_KEY", "GEOCODING_API_KEY", "N8N_WEBHOOK_SECRET"
  ])
  broker_secret_names = toset(["BROKER_CLIENT_P12", "BROKER_STORE_PASSWORD", "BROKER_SERVER_CA", "BROKER_RENEWAL_CA"])
  runtime_names = toset([
    "REPORTS_DB_URL", "REPORTS_DB_USER", "REPORTS_S3_BUCKET", "KAFKA_BOOTSTRAP_SERVERS",
    "OIDC_ISSUER_URI", "OIDC_JWKS_URI", "OIDC_AUDIENCE", "GROQ_ENABLED", "GROQ_MODEL",
    "GEOCODING_ENABLED", "GEOCODING_BASE_URL", "N8N_ENABLED", "N8N_WEBHOOK_URL",
    "DB_POOL_SIZE", "REPORTS_KAFKA_TOPIC", "REPORTS_STORAGE_BROKER_SIGNING_HOST"
  ])
}

resource "terraform_data" "guard" {
  lifecycle {
    precondition {
      condition = (
        (var.config.autoscaling == null || (local.synthetic && var.config.desired_count == 1)) &&
        (var.config.synthetic_load_seconds == 0 || (local.synthetic && var.config.autoscaling != null))
      )
      error_message = "Auto scaling is limited to the synthetic QA service with a baseline of one task. Synthetic load requires auto scaling."
    }
    precondition {
      condition     = !contains(var.open_alb_listener_ports, var.closed_listener_port)
      error_message = "The pilot listener port must remain closed in the ALB security group."
    }
    precondition {
      condition = local.synthetic ? (
        var.environment == "qa" && var.config.execution_role_arn == local.lab_role &&
        var.config.task_role_arn == null && length(var.config.secrets) == 0 &&
        length(var.config.environment) == 0 && contains([0, 1], var.config.desired_count)
        ) : local.intermediary ? (
        var.region == "us-east-1" && (var.clean_bootstrap || var.environment == "qa") &&
        (var.clean_bootstrap ? startswith(var.config.execution_role_arn, local.role_path) : var.config.execution_role_arn == local.lab_role) &&
        (var.environment == "qa" || var.academy_lab_role || basename(var.config.execution_role_arn) != "LabRole") &&
        var.config.task_role_arn == null
        ) : (
        startswith(var.config.execution_role_arn, local.role_path) &&
        try(startswith(var.config.task_role_arn, local.role_path), false) &&
        var.config.execution_role_arn != var.config.task_role_arn &&
        basename(var.config.execution_role_arn) != "LabRole" &&
        try(basename(var.config.task_role_arn) != "LabRole", false)
      )
      error_message = "Synthetic mode is restricted to QA and a configured baseline of zero or one task without an application role, variables or secrets. Application mode requires separate same-account roles and rejects LabRole."
    }
    precondition {
      condition = local.intermediary == (var.intermediary_routes != null) && (
        var.intermediary_routes == null || try(!var.intermediary_routes.forward || var.config.desired_count > 0, false)
      )
      error_message = "Specify both existing QA routes for intermediary mode and forward only with a running desired count."
    }
    precondition {
      condition = local.intermediary ? try(
        can(regex(var.clean_bootstrap ? "^https://[a-z0-9][a-z0-9.-]*[.][a-z0-9-]+:8443$" :
        "^https://[a-z0-9][a-z0-9.-]*[.]elb[.]us-east-1[.]amazonaws[.]com:8443$", var.config.intermediary.origin)) &&
        can(regex("^sg-[0-9a-f]+$", var.config.intermediary.security_group_id)) &&
        can(regex("^sg-[0-9a-f]+$", var.config.intermediary.rds_security_group_id)) &&
        var.config.intermediary.security_group_id != var.config.intermediary.rds_security_group_id &&
        can(regex("^${var.account_id}[.]dkr[.]ecr[.]${var.region}[.]amazonaws[.]com/${var.project_name}/[a-z0-9/-]+@sha256:[0-9a-f]{64}$", var.config.intermediary.renewer_image)) &&
        can(regex("^[0-9a-f]{64}$", var.config.intermediary.rds_ca_sha256)) &&
        can(regex("^jdbc:postgresql://${var.project_name}-${var.environment}-postgres[.][a-z0-9.-]+[.]us-east-1[.]rds[.]amazonaws[.]com:5432/[a-z_]+[?]sslmode=verify-full&sslrootcert=/tmp/reports-rds.pem$", var.config.environment.REPORTS_DB_URL)) &&
        var.config.environment.KAFKA_BOOTSTRAP_SERVERS == "127.0.0.1:1" &&
        var.config.environment.N8N_ENABLED == "false" &&
        !contains(keys(var.config.environment), "REPORTS_S3_BUCKET") &&
        !contains(keys(var.config.secrets), "N8N_WEBHOOK_SECRET") &&
        alltrue([for name in local.broker_secret_names : contains(keys(var.config.secrets), name)]),
        false
      ) : var.config.intermediary == null
      error_message = "Intermediary mode requires the QA broker and RDS groups, an immutable renewer, verified RDS TLS, scoped broker secrets, and paused Kafka and n8n."
    }
    precondition {
      condition = local.synthetic || (
        length(setsubtract(toset(keys(var.config.environment)), local.runtime_names)) == 0 &&
        length(setsubtract(toset(keys(var.config.secrets)), local.intermediary ? setunion(local.secret_names, local.broker_secret_names) : local.secret_names)) == 0 &&
        alltrue([for name, arn in var.config.secrets :
          arn == "${local.ssm_path}${name}" ||
          (local.intermediary && !var.clean_bootstrap && name == "REPORTS_DB_PASSWORD" && arn == "arn:aws:ssm:${var.region}:${var.account_id}:parameter/${var.project_name}/${var.environment}/rds/cutover/reports/DB_PASSWORD")
        ]) &&
        contains(keys(var.config.secrets), "REPORTS_DB_PASSWORD") &&
        alltrue([for name in(local.intermediary ? ["REPORTS_DB_URL", "REPORTS_DB_USER", "KAFKA_BOOTSTRAP_SERVERS"] : ["REPORTS_DB_URL", "REPORTS_DB_USER", "REPORTS_S3_BUCKET", "KAFKA_BOOTSTRAP_SERVERS"]) :
          trimspace(lookup(var.config.environment, name, "")) != ""
        ]) &&
        alltrue([for name in ["OIDC_ISSUER_URI", "OIDC_JWKS_URI"] :
          startswith(lookup(var.config.environment, name, ""), "https://")
        ])
      )
      error_message = "Use explicit Reports configuration, HTTPS OIDC issuer and JWKS, and only per-variable SSM references under the environment's Reports ECS path."
    }
  }
}

resource "aws_ecs_cluster" "this" {
  name       = local.synthetic ? "${var.name}-pilot" : var.name
  tags       = var.tags
  depends_on = [terraform_data.guard]
}

resource "aws_cloudwatch_log_group" "this" {
  name              = "/ecs/${aws_ecs_cluster.this.name}"
  retention_in_days = var.config.log_retention_days
  tags              = var.tags
}

locals {
  parked_revision = var.config.parked_command_sha256 != null
  synthetic_command = join("\n", compact([
    var.config.synthetic_load_seconds == 0 ? "" : replace(templatefile("${path.module}/synthetic-cpu-load.sh.tftpl", { seconds = var.config.synthetic_load_seconds }), "\r\n", "\n"),
    replace(file("${path.module}/synthetic-health.sh"), "\r\n", "\n")
  ]))
  parked_command = "${local.synthetic_command}\n"
}

resource "aws_ecs_task_definition" "this" {
  family                   = aws_ecs_cluster.this.name
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.config.cpu
  memory                   = var.config.memory
  execution_role_arn       = var.config.execution_role_arn
  task_role_arn            = var.config.task_role_arn

  lifecycle {
    create_before_destroy = true

    precondition {
      condition = !local.parked_revision || (
        var.environment == "qa" && local.synthetic && var.config.desired_count == 0 &&
        var.config.synthetic_load_seconds == 0 && local.port == 8080 &&
        sha256(local.parked_command) == var.config.parked_command_sha256
      )
      error_message = "Parked compatibility requires the verified QA synthetic command and zero desired tasks."
    }
  }

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  dynamic "volume" {
    for_each = local.intermediary ? [1] : []
    content {
      name = "storage-identity"
    }
  }

  container_definitions = jsonencode(concat([merge({
    name      = "reports"
    image     = "${var.repository_url}@${var.config.image_digest}"
    essential = true
    portMappings = [merge({
      containerPort = local.port
      protocol      = "tcp"
    }, local.parked_revision ? { hostPort = local.port } : {})]
    environment = concat(
      [{ name = "AWS_REGION", value = var.region }],
      [for name, value in var.config.environment : { name = name, value = value }]
    )
    secrets = [for name, arn in var.config.secrets : { name = name, valueFrom = arn }]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.this.name
        awslogs-region        = var.region
        awslogs-stream-prefix = "reports"
      }
    }
    }, { for key, value in local.broker_application : key => value if local.intermediary }, local.synthetic ? {
    entryPoint = ["/bin/sh", "-ec"]
    command    = [local.parked_revision ? local.parked_command : local.synthetic_command]
  } : {})], [for sidecar in local.broker_sidecars : sidecar if local.intermediary]))

  tags = var.tags
}

resource "aws_ecs_service" "this" {
  name                               = "reports"
  cluster                            = aws_ecs_cluster.this.arn
  task_definition                    = aws_ecs_task_definition.this.arn
  desired_count                      = var.config.desired_count
  launch_type                        = "FARGATE"
  platform_version                   = "1.4.0"
  health_check_grace_period_seconds  = local.intermediary ? 120 : 60
  deployment_minimum_healthy_percent = 100
  deployment_maximum_percent         = 200
  wait_for_steady_state              = true

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = var.public_subnet_ids
    security_groups  = [aws_security_group.task.id]
    assign_public_ip = true
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.this.arn
    container_name   = "reports"
    container_port   = local.port
  }

  dynamic "load_balancer" {
    for_each = aws_lb_target_group.intermediary_api
    content {
      target_group_arn = load_balancer.value.arn
      container_name   = "reports"
      container_port   = local.port
    }
  }

  tags = var.tags
  depends_on = [
    aws_lb_listener.pilot,
    aws_lb_listener_rule.intermediary_public,
    aws_lb_listener_rule.intermediary_api,
    aws_vpc_security_group_ingress_rule.intermediary_from_api,
    aws_vpc_security_group_egress_rule.intermediary_api_to_task,
    aws_vpc_security_group_ingress_rule.task_from_alb,
    aws_vpc_security_group_egress_rule.alb_to_task,
    aws_vpc_security_group_egress_rule.task_https,
    aws_vpc_security_group_egress_rule.task_to_data,
    aws_vpc_security_group_ingress_rule.data_from_task,
    aws_vpc_security_group_egress_rule.intermediary,
    aws_vpc_security_group_ingress_rule.intermediary,
    aws_vpc_security_group_egress_rule.events,
    aws_vpc_security_group_ingress_rule.events,
  ]
}
