terraform {
  required_version = ">= 1.10.0, < 2.0.0"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
}

provider "aws" {
  region              = "us-east-1"
  profile             = "huellamap-qa"
  allowed_account_ids = ["485209667102"]
}

variable "network" {
  type = object({
    vpc                  = string
    subnets              = list(string)
    broker_group         = string
    isolated_rds_group   = string
    probe_group          = string
    storage_client_group = optional(string)
  })
}

variable "image" {
  type = string
  validation {
    condition     = can(regex("^485209667102[.]dkr[.]ecr[.]us-east-1[.]amazonaws[.]com/hm36-storage-reports-pilot[^@]*@sha256:[0-9a-f]{64}$", var.image))
    error_message = "Use a digest from a dedicated QA pilot repository."
  }
}

variable "targets" {
  type = object({
    rds_host        = string
    broker_origin   = string
    s3_signing_host = string
    rds_ca_sha256   = string
    oidc_issuer     = string
  })
  validation {
    condition = (
      can(regex("^[a-z0-9.-]+[.]us-east-1[.]rds[.]amazonaws[.]com$", var.targets.rds_host)) &&
      can(regex("^[a-f0-9]{64}$", var.targets.rds_ca_sha256)) &&
      can(regex("^https://(10[.]10[.][0-9.]+|internal-hm36-full-acceptance-broker-[a-z0-9]+[.]elb[.]us-east-1[.]amazonaws[.]com|hm36-full-acceptance-broker-[a-z0-9]+[.]elb[.]us-east-1[.]amazonaws[.]com):8443$", var.targets.broker_origin)) &&
      can(regex("^hm36-qa-storage-poc-485209667102-[0-9a-f]{8}[.]s3[.]us-east-1[.]amazonaws[.]com$", var.targets.s3_signing_host)) &&
      can(regex("^https://10[.]10[.][0-9.]+:8444/pilot$", var.targets.oidc_issuer))
    )
    error_message = "Use the private isolated broker and issuer, RDS endpoint and dedicated synthetic Amazon S3 bucket."
  }
}

variable "certificate_delivery" {
  type = object({
    file_system  = string
    access_point = string
  })
  default = null
}

variable "csr_renewal_image" {
  description = "Opt-in immutable image for the isolated task-local CSR renewer."
  type        = string
  default     = null
  validation {
    condition = var.csr_renewal_image == null ? true : can(regex(
      "^485209667102[.]dkr[.]ecr[.]us-east-1[.]amazonaws[.]com/hm36-storage-reports-pilot[^@]*@sha256:[0-9a-f]{64}$",
      var.csr_renewal_image
    ))
    error_message = "Use an immutable digest in the dedicated pilot ECR repository."
  }
}

variable "gateway_issuer" {
  type    = string
  default = null
  validation {
    condition = var.gateway_issuer == null ? true : can(regex(
    "^https://[a-z0-9]+[.]execute-api[.]us-east-1[.]amazonaws[.]com/pilot$", var.gateway_issuer))
    error_message = "The optional issuer must belong to the isolated execute-api pilot."
  }
}

variable "desired_count" {
  type    = number
  default = 0
  validation {
    condition     = contains([0, 1, 2], var.desired_count)
    error_message = "The pilot is restricted to zero, one or two tasks."
  }
}

locals {
  name   = "hm36-qa-reports-storage-pilot"
  prefix = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/hm36-storage-sdk-pilot"
  secrets = toset(concat(
    ["REPORTS_DB_PASSWORD", "PILOT_STORE_PASSWORD", "PILOT_ISSUER_CA"],
    var.certificate_delivery == null ? ["PILOT_CLIENT_P12"] : [],
  ))
  launch = <<-SCRIPT
    umask 077
    if [ -n "${"$"}{AWS_ACCESS_KEY_ID:-}${"$"}{AWS_SECRET_ACCESS_KEY:-}${"$"}{AWS_SESSION_TOKEN:-}${"$"}{AWS_CONTAINER_CREDENTIALS_RELATIVE_URI:-}${"$"}{AWS_CONTAINER_CREDENTIALS_FULL_URI:-}${"$"}{AWS_WEB_IDENTITY_TOKEN_FILE:-}" ]; then
      echo 'Unexpected task AWS credential source' >&2
      exit 1
    fi
    mkdir -p /tmp/hm36-storage
    if [ -n "$PILOT_CLIENT_P12" ]; then
      printf '%s' "$PILOT_CLIENT_P12" | base64 -d > "$REPORTS_STORAGE_BROKER_IDENTITY.pending"
      mv -f "$REPORTS_STORAGE_BROKER_IDENTITY.pending" "$REPORTS_STORAGE_BROKER_IDENTITY"
    fi
    test -s "$REPORTS_STORAGE_BROKER_IDENTITY"
    wget -q -O /tmp/hm36-storage/rds.pem https://truststore.pki.rds.amazonaws.com/us-east-1/us-east-1-bundle.pem
    printf '%s  %s\n' "$PILOT_RDS_CA_SHA256" /tmp/hm36-storage/rds.pem | sha256sum -c - >/dev/null
    export REPORTS_STORAGE_BROKER_STORE_PASSWORD="$PILOT_STORE_PASSWORD"
    printf '%s\n' "$PILOT_ISSUER_CA" > /tmp/hm36-storage/issuer.pem
    keytool -importcert -noprompt -alias synthetic-broker -file /tmp/hm36-storage/issuer.pem -keystore /tmp/hm36-storage/trust.p12 -storepass "$PILOT_STORE_PASSWORD" >/dev/null
    # The separate JVM store contains only the public synthetic issuer CA.
    keytool -importcert -noprompt -alias synthetic-issuer -file /tmp/hm36-storage/issuer.pem -keystore /tmp/hm36-storage/issuer.p12 -storepass changeit >/dev/null
    export JAVA_TOOL_OPTIONS="$JAVA_TOOL_OPTIONS -Djavax.net.ssl.trustStore=/tmp/hm36-storage/issuer.p12 -Djavax.net.ssl.trustStorePassword=changeit"
    unset PILOT_CLIENT_P12 PILOT_STORE_PASSWORD PILOT_ISSUER_CA
    exec java -jar /app/reports-service.jar
  SCRIPT
}

resource "aws_security_group" "tasks" {
  name        = local.name
  description = "Private application port and isolated pilot dependencies"
  vpc_id      = var.network.vpc

  lifecycle {
    precondition {
      condition = (
        (var.network.storage_client_group != null) == !startswith(var.targets.broker_origin, "https://10.10.") &&
        (var.certificate_delivery == null || var.network.storage_client_group != null)
      )
      error_message = "Use the dedicated storage client security group with the NLB. Certificate delivery requires that isolated path."
    }

    precondition {
      condition = (
        var.network.broker_group != "sg-0e441456acfddb284" &&
        var.network.probe_group != "sg-0e441456acfddb284" &&
        var.network.isolated_rds_group != "sg-07c77796530ecd798"
      )
      error_message = "Use dedicated pilot security groups. Do not reference either live application or live RDS security group."
    }
  }
}

resource "aws_vpc_security_group_ingress_rule" "reports_probe" {
  security_group_id            = aws_security_group.tasks.id
  referenced_security_group_id = var.network.probe_group
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_vpc_security_group_egress_rule" "probe_to_reports" {
  security_group_id            = var.network.probe_group
  referenced_security_group_id = aws_security_group.tasks.id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_vpc_security_group_egress_rule" "https" {
  security_group_id = aws_security_group.tasks.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  description       = "ECR and AWS execution-plane HTTPS"
}

resource "aws_vpc_security_group_egress_rule" "dependencies" {
  for_each = merge(var.network.storage_client_group == null ? { storage = { group = var.network.broker_group, port = 8443 } } : {}, {
    oidc     = { group = var.network.broker_group, port = 8444 }
    database = { group = var.network.isolated_rds_group, port = 5432 }
  })
  security_group_id            = aws_security_group.tasks.id
  referenced_security_group_id = each.value.group
  ip_protocol                  = "tcp"
  from_port                    = each.value.port
  to_port                      = each.value.port
}

resource "aws_vpc_security_group_ingress_rule" "dependencies" {
  for_each = aws_vpc_security_group_egress_rule.dependencies

  security_group_id            = each.value.referenced_security_group_id
  referenced_security_group_id = aws_security_group.tasks.id
  ip_protocol                  = "tcp"
  from_port                    = each.value.from_port
  to_port                      = each.value.to_port
}

resource "aws_cloudwatch_log_group" "pilot" {
  name              = "/ecs/${local.name}"
  retention_in_days = 1
}

resource "aws_ecs_task_definition" "reports" {
  family                   = local.name
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  execution_role_arn       = "arn:aws:iam::485209667102:role/LabRole"
  cpu                      = 512
  memory                   = 2048

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  dynamic "volume" {
    for_each = var.certificate_delivery == null ? [] : [var.certificate_delivery]
    content {
      name = "storage-identity"
      efs_volume_configuration {
        file_system_id     = volume.value.file_system
        transit_encryption = "ENABLED"
        authorization_config {
          access_point_id = volume.value.access_point
          iam             = "DISABLED"
        }
      }
    }
  }

  lifecycle {
    precondition {
      condition = var.csr_renewal_image == null || (
        var.certificate_delivery == null && var.network.storage_client_group != null
      )
      error_message = "CSR renewal uses only the task-local volume and the dedicated NLB network path."
    }
  }

  dynamic "volume" {
    for_each = var.csr_renewal_image == null ? [] : [1]
    content {
      name = "storage-identity"
    }
  }

  container_definitions = jsonencode(concat([{
    mountPoints = var.certificate_delivery == null && var.csr_renewal_image == null ? [] : [{
      sourceVolume  = "storage-identity"
      containerPath = "/run/hm36-storage-identity"
      readOnly      = var.csr_renewal_image == null
    }]
    dependsOn    = var.csr_renewal_image == null ? [] : [{ containerName = "identity-volume-init", condition = "SUCCESS" }]
    name         = "reports"
    image        = var.image
    user         = "10001"
    essential    = true
    entryPoint   = ["/bin/sh", "-ec"]
    command      = [replace(local.launch, "\r\n", "\n")]
    portMappings = [{ containerPort = 8080, protocol = "tcp" }]
    environment = [for name, value in {
      PILOT_RDS_CA_SHA256                 = var.targets.rds_ca_sha256
      AWS_EC2_METADATA_DISABLED           = "true"
      REPORTS_DB_URL                      = "jdbc:postgresql://${var.targets.rds_host}:5432/reports_storage_pilot?sslmode=verify-full&sslrootcert=/tmp/hm36-storage/rds.pem&connectTimeout=5"
      REPORTS_DB_USER                     = "reports_storage_pilot"
      HUELLAMAP_STORAGE_PROVIDER          = "broker"
      REPORTS_STORAGE_PROVIDER            = "broker"
      REPORTS_STORAGE_BROKER_ORIGIN       = var.targets.broker_origin
      REPORTS_STORAGE_BROKER_SIGNING_HOST = var.targets.s3_signing_host
      REPORTS_STORAGE_BROKER_IDENTITY     = var.certificate_delivery == null && var.csr_renewal_image == null ? "/tmp/hm36-storage/client.p12" : "/run/hm36-storage-identity/client.p12"
      REPORTS_STORAGE_BROKER_TRUST        = "/tmp/hm36-storage/trust.p12"
      OIDC_ISSUER_URI                     = coalesce(var.gateway_issuer, var.targets.oidc_issuer)
      OIDC_JWKS_URI                       = "${var.targets.oidc_issuer}/jwks"
      OIDC_AUDIENCE                       = "reports-service"
      SPRING_FLYWAY_ENABLED               = "false"
      HUELLAMAP_EVENTS_ENABLED            = "false"
      KAFKA_BOOTSTRAP_SERVERS             = "127.0.0.1:1"
      N8N_ENABLED                         = "false"
      GROQ_ENABLED                        = "false"
      GEOCODING_ENABLED                   = "false"
    } : { name = name, value = value }]
    secrets = [for name in local.secrets : { name = name, valueFrom = "${local.prefix}/${name}" }]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.pilot.name
        awslogs-region        = "us-east-1"
        awslogs-stream-prefix = "isolated"
      }
    }
    }], [for container in [{
      name        = "identity-volume-init"
      image       = var.csr_renewal_image
      user        = "0"
      essential   = false
      entryPoint  = ["/bin/sh", "-ec"]
      command     = ["chown 10001:10001 /run/hm36-storage-identity; chmod 0700 /run/hm36-storage-identity"]
      mountPoints = [{ sourceVolume = "storage-identity", containerPath = "/run/hm36-storage-identity", readOnly = false }]
      }, {
      name       = "identity-renewer"
      image      = var.csr_renewal_image
      user       = "10001:10001"
      essential  = true
      dependsOn  = [{ containerName = "identity-volume-init", condition = "SUCCESS" }]
      entryPoint = ["/bin/sh", "-ec"]
      command = [replace(<<-SH
      umask 077
      printf '%s\n' "$PILOT_ISSUER_CA" > /tmp/broker-server-ca.pem
      printf '%s\n' "$PILOT_RENEWAL_CA" > /tmp/renewal-issuer-ca.pem
      export REPORTS_STORAGE_BROKER_STORE_PASSWORD="$PILOT_STORE_PASSWORD"
      unset PILOT_STORE_PASSWORD PILOT_RENEWAL_CA PILOT_ISSUER_CA
      for retry in $(seq 1 90); do
        if [ -s "$REPORTS_STORAGE_BROKER_IDENTITY" ]; then
          exec python /opt/renewal/renew_task_identity.py --watch
        fi
        sleep 2
      done
      exit 1
    SH
      , "\r\n", "\n")]
      environment = [for name, value in {
        AWS_EC2_METADATA_DISABLED       = "true"
        REPORTS_STORAGE_BROKER_ORIGIN   = var.targets.broker_origin
        REPORTS_STORAGE_BROKER_IDENTITY = "/run/hm36-storage-identity/client.p12"
        REPORTS_RENEWAL_SERVER_CA       = "/tmp/broker-server-ca.pem"
        REPORTS_RENEWAL_ISSUER_CA       = "/tmp/renewal-issuer-ca.pem"
      } : { name = name, value = value }]
      secrets = [for name in ["PILOT_STORE_PASSWORD", "PILOT_ISSUER_CA", "PILOT_RENEWAL_CA"] :
      { name = name, valueFrom = "${local.prefix}/${name}" }]
      mountPoints = [{ sourceVolume = "storage-identity", containerPath = "/run/hm36-storage-identity", readOnly = false }]
  }] : container if var.csr_renewal_image != null]))
}

resource "aws_ecs_service" "reports" {
  name                   = local.name
  cluster                = "arn:aws:ecs:us-east-1:485209667102:cluster/huellamap-qa-identity-fargate"
  task_definition        = aws_ecs_task_definition.reports.arn
  desired_count          = var.desired_count
  launch_type            = "FARGATE"
  enable_execute_command = false

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = var.network.subnets
    security_groups  = compact([aws_security_group.tasks.id, var.network.storage_client_group])
    assign_public_ip = true
  }

  health_check_grace_period_seconds = 120
  load_balancer {
    target_group_arn = aws_lb_target_group.pilot.arn
    container_name   = "reports"
    container_port   = 8080
  }
  depends_on = [aws_vpc_security_group_ingress_rule.dependencies, aws_lb_listener.pilot]
}
