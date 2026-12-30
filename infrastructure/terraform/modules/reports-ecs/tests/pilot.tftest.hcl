mock_provider "aws" {}

variables {
  name                    = "huellamap-qa-reports"
  environment             = "qa"
  account_id              = "485209667102"
  region                  = "us-east-1"
  repository_url          = "485209667102.dkr.ecr.us-east-1.amazonaws.com/huellamap/reports-service"
  vpc_id                  = "vpc-00000000000000001"
  public_subnet_ids       = ["subnet-00000000000000001"]
  alb_arn                 = "arn:aws:elasticloadbalancing:us-east-1:485209667102:loadbalancer/app/test/1234567890abcdef"
  alb_security_group_id   = "sg-00000000000000001"
  closed_listener_port    = 18080
  open_alb_listener_ports = [80, 443]
  data_security_group_id  = "sg-00000000000000002"
  data_ports              = [5432, 9092]
  tags                    = {}

  config = {
    mode               = "synthetic"
    image_digest       = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    execution_role_arn = "arn:aws:iam::485209667102:role/LabRole"
    cpu                = 512
    memory             = 2048
    desired_count      = 1
    log_retention_days = 14
    environment        = {}
    secrets            = {}
  }
}

run "synthetic_isolation" {
  command = plan

  assert {
    condition     = length(aws_vpc_security_group_ingress_rule.data_from_task) == 0 && length(aws_vpc_security_group_egress_rule.task_to_data) == 0
    error_message = "Synthetic tasks must have no data security group rules."
  }

  assert {
    condition     = aws_ecs_task_definition.this.task_role_arn == null && length(jsondecode(aws_ecs_task_definition.this.container_definitions)[0].secrets) == 0
    error_message = "Synthetic tasks must have no application role or secrets."
  }

  assert {
    condition     = aws_lb_target_group.this.target_type == "ip" && aws_lb_listener.pilot[0].port == 18080 && aws_vpc_security_group_ingress_rule.task_from_alb.referenced_security_group_id == var.alb_security_group_id
    error_message = "The pilot requires an IP target group on the closed listener and ALB-only task ingress."
  }
}

run "reject_open_listener" {
  command = plan

  variables {
    open_alb_listener_ports = [80, 443, 18080]
  }

  expect_failures = [terraform_data.guard]
}

run "reject_lab_role_for_application" {
  command = plan

  variables {
    config = merge(var.config, {
      mode          = "application"
      task_role_arn = "arn:aws:iam::485209667102:role/ReportsTaskRole"
      environment = {
        REPORTS_DB_URL          = "jdbc:postgresql://10.10.0.5:5432/reports"
        REPORTS_DB_USER         = "reports"
        REPORTS_S3_BUCKET       = "test-reports"
        KAFKA_BOOTSTRAP_SERVERS = "10.10.0.5:9092"
        OIDC_ISSUER_URI         = "https://example.test/auth/realms/test"
        OIDC_JWKS_URI           = "https://example.test/auth/realms/test/protocol/openid-connect/certs"
      }
      secrets = {
        REPORTS_DB_PASSWORD = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/reports-service/ecs/REPORTS_DB_PASSWORD"
      }
    })
  }

  expect_failures = [terraform_data.guard]
}

run "reject_sibling_secret" {
  command = plan

  variables {
    config = merge(var.config, {
      mode               = "application"
      execution_role_arn = "arn:aws:iam::485209667102:role/ReportsExecutionRole"
      task_role_arn      = "arn:aws:iam::485209667102:role/ReportsTaskRole"
      environment = {
        REPORTS_DB_URL          = "jdbc:postgresql://10.10.0.5:5432/reports"
        REPORTS_DB_USER         = "reports"
        REPORTS_S3_BUCKET       = "test-reports"
        KAFKA_BOOTSTRAP_SERVERS = "10.10.0.5:9092"
        OIDC_ISSUER_URI         = "https://example.test/auth/realms/test"
        OIDC_JWKS_URI           = "https://example.test/auth/realms/test/protocol/openid-connect/certs"
      }
      secrets = {
        REPORTS_DB_PASSWORD = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/identity-service/ecs/REPORTS_DB_PASSWORD"
      }
    })
  }

  expect_failures = [terraform_data.guard]
}


run "autoscaling_is_bounded" {
  command = plan

  variables {
    config = merge(var.config, {
      autoscaling = {
        scale_out_cooldown = 45
        scale_in_cooldown  = 120
      }
      synthetic_load_seconds = 360
    })
  }

  assert {
    condition     = aws_appautoscaling_target.reports[0].min_capacity == 1 && aws_appautoscaling_target.reports[0].max_capacity == 2
    error_message = "Synthetic auto scaling must stay between one and two tasks."
  }

  assert {
    condition = (
      aws_appautoscaling_policy.reports_cpu[0].target_tracking_scaling_policy_configuration[0].target_value == 60 &&
      aws_appautoscaling_policy.reports_cpu[0].target_tracking_scaling_policy_configuration[0].scale_out_cooldown == 45 &&
      aws_appautoscaling_policy.reports_cpu[0].target_tracking_scaling_policy_configuration[0].scale_in_cooldown == 120
    )
    error_message = "CPU tracking must use the fixed target and configured cooldowns."
  }
}

run "park_without_load_or_policy" {
  command = plan

  variables {
    config = merge(var.config, { desired_count = 0 })
  }

  assert {
    condition = (
      aws_ecs_service.this.desired_count == 0 && length(aws_appautoscaling_target.reports) == 0 &&
      !strcontains(jsondecode(aws_ecs_task_definition.this.container_definitions)[0].command[0], "HM36_CPU_LOAD_START")
    )
    error_message = "A parked pilot must have no tasks, scalable target or CPU load command."
  }
}

run "qa_intermediary_has_no_task_credentials" {
  command = plan

  variables {
    intermediary_routes = {
      forward                   = false
      public_listener_arn       = "arn:aws:elasticloadbalancing:us-east-1:485209667102:listener/app/public/1234567890abcdef/1234567890abcdef"
      private_listener_arn      = "arn:aws:elasticloadbalancing:us-east-1:485209667102:listener/app/private/1234567890abcdef/1234567890abcdef"
      private_security_group_id = "sg-00000000000000005"
    }

    config = merge(var.config, {
      mode = "intermediary"
      intermediary = {
        origin                = "https://internal-reports-123.elb.us-east-1.amazonaws.com:8443"
        security_group_id     = "sg-00000000000000003"
        rds_security_group_id = "sg-00000000000000004"
        renewer_image         = "485209667102.dkr.ecr.us-east-1.amazonaws.com/huellamap/reports-service@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        rds_ca_sha256         = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      }
      environment = {
        REPORTS_DB_URL          = "jdbc:postgresql://huellamap-qa-postgres.example.us-east-1.rds.amazonaws.com:5432/reports?sslmode=verify-full&sslrootcert=/tmp/reports-rds.pem"
        REPORTS_DB_USER         = "reports"
        KAFKA_BOOTSTRAP_SERVERS = "127.0.0.1:1"
        N8N_ENABLED             = "false"
        OIDC_ISSUER_URI         = "https://example.test/auth/realms/test"
        OIDC_JWKS_URI           = "https://example.test/auth/realms/test/protocol/openid-connect/certs"
      }
      secrets = {
        for name in ["REPORTS_DB_PASSWORD", "BROKER_CLIENT_P12", "BROKER_STORE_PASSWORD", "BROKER_SERVER_CA", "BROKER_RENEWAL_CA"] :
        name => "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/reports-service/ecs/${name}"
      }
    })
  }

  assert {
    condition     = aws_ecs_task_definition.this.task_role_arn == null && aws_ecs_task_definition.this.execution_role_arn == var.config.execution_role_arn
    error_message = "Intermediary tasks must use the execution role without an application role."
  }

  assert {
    condition     = length(aws_vpc_security_group_egress_rule.task_to_data) == 0 && local.broker_application.environment[index([for item in local.broker_application.environment : item.name], "SPRING_FLYWAY_ENABLED")].value == "false"
    error_message = "The broker workload must bypass the legacy data host and keep Flyway disabled."
  }

  assert {
    condition = (
      length(aws_vpc_security_group_egress_rule.events) == 0 &&
      jsondecode(aws_ecs_task_definition.this.container_definitions)[0].command[0] == local.intermediary_launch &&
      !strcontains(aws_ecs_task_definition.this.container_definitions, "SPRING_KAFKA")
    )
    error_message = "Without events the task must not change or reach Kafka and n8n."
  }
}

run "reject_intermediary_missing_tls_and_network" {
  command = plan

  variables {
    config = merge(var.config, { mode = "intermediary" })
  }

  expect_failures = [terraform_data.guard]
}

run "reject_intermediary_task_role" {
  command = plan

  variables {
    config = merge(var.config, {
      mode          = "intermediary"
      task_role_arn = "arn:aws:iam::485209667102:role/LabRole"
    })
  }

  expect_failures = [terraform_data.guard]
}

run "preserve_parked_qa_task_definition" {
  command = plan

  variables {
    config = merge(var.config, {
      desired_count         = 0
      parked_command_sha256 = "2bd37fdf186131cae1405521a0452fb94b524cf1889952ba79ae852000f96c1a"
    })
  }

  assert {
    condition = (
      sha256(jsondecode(aws_ecs_task_definition.this.container_definitions)[0].command[0]) == var.config.parked_command_sha256 &&
      jsondecode(aws_ecs_task_definition.this.container_definitions)[0].portMappings[0].hostPort == 8080
    )
    error_message = "The parked pilot must preserve the registered command and explicit host port."
  }
}

run "reject_parked_command_on_running_pilot" {
  command = plan

  variables {
    config = merge(var.config, {
      parked_command_sha256 = "2bd37fdf186131cae1405521a0452fb94b524cf1889952ba79ae852000f96c1a"
    })
  }

  expect_failures = [aws_ecs_task_definition.this]
}

run "the_internal_operation_is_not_public" {
  command = plan

  variables {
    intermediary_routes = {
      forward                   = true
      public_listener_arn       = "arn:aws:elasticloadbalancing:us-east-1:485209667102:listener/app/public/1234567890abcdef/1234567890abcdef"
      private_listener_arn      = "arn:aws:elasticloadbalancing:us-east-1:485209667102:listener/app/private/1234567890abcdef/1234567890abcdef"
      private_security_group_id = "sg-00000000000000005"
    }

    config = merge(var.config, {
      mode = "intermediary"
      intermediary = {
        origin                = "https://internal-reports-123.elb.us-east-1.amazonaws.com:8443"
        security_group_id     = "sg-00000000000000003"
        rds_security_group_id = "sg-00000000000000004"
        renewer_image         = "485209667102.dkr.ecr.us-east-1.amazonaws.com/huellamap/reports-service@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        rds_ca_sha256         = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      }
      environment = {
        REPORTS_DB_URL          = "jdbc:postgresql://huellamap-qa-postgres.example.us-east-1.rds.amazonaws.com:5432/reports?sslmode=verify-full&sslrootcert=/tmp/reports-rds.pem"
        REPORTS_DB_USER         = "reports"
        KAFKA_BOOTSTRAP_SERVERS = "127.0.0.1:1"
        N8N_ENABLED             = "false"
        OIDC_ISSUER_URI         = "https://example.test/auth/realms/test"
        OIDC_JWKS_URI           = "https://example.test/auth/realms/test/protocol/openid-connect/certs"
      }
      secrets = {
        for name in ["REPORTS_DB_PASSWORD", "BROKER_CLIENT_P12", "BROKER_STORE_PASSWORD", "BROKER_SERVER_CA", "BROKER_RENEWAL_CA"] :
        name => "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/reports-service/ecs/${name}"
      }
    })
  }

  assert {
    condition = (
      aws_lb_listener_rule.internal_operation["live"].priority < aws_lb_listener_rule.intermediary_public["live"].priority &&
      aws_lb_listener_rule.internal_operation["live"].listener_arn == aws_lb_listener_rule.intermediary_public["live"].listener_arn &&
      one(aws_lb_listener_rule.internal_operation["live"].action).type == "fixed-response" &&
      one(one(aws_lb_listener_rule.internal_operation["live"].action).fixed_response).status_code == "404" &&
      one(one(aws_lb_listener_rule.internal_operation["live"].condition).path_pattern).values == toset(["/api/reports/organization-reports*"])
    )
    error_message = "The public balancer must refuse the internal organization reports operation."
  }
}

run "events_use_tls_and_only_the_needed_ports" {
  command = plan

  variables {
    intermediary_routes = {
      forward                   = false
      public_listener_arn       = "arn:aws:elasticloadbalancing:us-east-1:485209667102:listener/app/public/1234567890abcdef/1234567890abcdef"
      private_listener_arn      = "arn:aws:elasticloadbalancing:us-east-1:485209667102:listener/app/private/1234567890abcdef/1234567890abcdef"
      private_security_group_id = "sg-00000000000000005"
    }

    config = merge(var.config, {
      events = { kafka_bootstrap = "10.10.0.10:9094", outbox = true, backfill = false, n8n_webhook_url = "https://10.10.0.10:8443/webhook/huellamap-report" }
      mode   = "intermediary"
      intermediary = {
        origin                = "https://internal-reports-123.elb.us-east-1.amazonaws.com:8443"
        security_group_id     = "sg-00000000000000003"
        rds_security_group_id = "sg-00000000000000004"
        renewer_image         = "485209667102.dkr.ecr.us-east-1.amazonaws.com/huellamap/reports-service@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        rds_ca_sha256         = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      }
      environment = {
        REPORTS_DB_URL          = "jdbc:postgresql://huellamap-qa-postgres.example.us-east-1.rds.amazonaws.com:5432/reports?sslmode=verify-full&sslrootcert=/tmp/reports-rds.pem"
        REPORTS_DB_USER         = "reports"
        KAFKA_BOOTSTRAP_SERVERS = "127.0.0.1:1"
        N8N_ENABLED             = "false"
        OIDC_ISSUER_URI         = "https://example.test/auth/realms/test"
        OIDC_JWKS_URI           = "https://example.test/auth/realms/test/protocol/openid-connect/certs"
      }
      secrets = {
        for name in ["REPORTS_DB_PASSWORD", "BROKER_CLIENT_P12", "BROKER_STORE_PASSWORD", "BROKER_SERVER_CA", "BROKER_RENEWAL_CA"] :
        name => "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/reports-service/ecs/${name}"
      }
    })
  }

  assert {
    condition = (
      sort([for rule in aws_vpc_security_group_egress_rule.events : tostring(rule.from_port)]) == tolist(["8443", "9094"]) &&
      local.events_environment.KAFKA_BOOTSTRAP_SERVERS == "10.10.0.10:9094" &&
      local.events_environment.HUELLAMAP_EVENTS_BACKFILL_ENABLED == "false" &&
      local.events_secrets.SPRING_KAFKA_SSL_KEY_STORE_KEY == "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/kafka/reports/key-pem" &&
      endswith(jsondecode(aws_ecs_task_definition.this.container_definitions)[0].command[0], local.intermediary_launch)
    )
    error_message = "Events must use the Reports certificate and only the Kafka and webhook ports."
  }
}

run "n8n_needs_the_outbox" {
  command = plan

  variables {
    intermediary_routes = {
      forward                   = false
      public_listener_arn       = "arn:aws:elasticloadbalancing:us-east-1:485209667102:listener/app/public/1234567890abcdef/1234567890abcdef"
      private_listener_arn      = "arn:aws:elasticloadbalancing:us-east-1:485209667102:listener/app/private/1234567890abcdef/1234567890abcdef"
      private_security_group_id = "sg-00000000000000005"
    }

    config = merge(var.config, {
      events = { kafka_bootstrap = "10.10.0.10:9094", outbox = false, backfill = false, n8n_webhook_url = "https://10.10.0.10:8443/webhook/huellamap-report" }
      mode   = "intermediary"
      intermediary = {
        origin                = "https://internal-reports-123.elb.us-east-1.amazonaws.com:8443"
        security_group_id     = "sg-00000000000000003"
        rds_security_group_id = "sg-00000000000000004"
        renewer_image         = "485209667102.dkr.ecr.us-east-1.amazonaws.com/huellamap/reports-service@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        rds_ca_sha256         = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      }
      environment = {
        REPORTS_DB_URL          = "jdbc:postgresql://huellamap-qa-postgres.example.us-east-1.rds.amazonaws.com:5432/reports?sslmode=verify-full&sslrootcert=/tmp/reports-rds.pem"
        REPORTS_DB_USER         = "reports"
        KAFKA_BOOTSTRAP_SERVERS = "127.0.0.1:1"
        N8N_ENABLED             = "false"
        OIDC_ISSUER_URI         = "https://example.test/auth/realms/test"
        OIDC_JWKS_URI           = "https://example.test/auth/realms/test/protocol/openid-connect/certs"
      }
      secrets = {
        for name in ["REPORTS_DB_PASSWORD", "BROKER_CLIENT_P12", "BROKER_STORE_PASSWORD", "BROKER_SERVER_CA", "BROKER_RENEWAL_CA"] :
        name => "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/reports-service/ecs/${name}"
      }
    })
  }

  expect_failures = [terraform_data.events_guard]
}
