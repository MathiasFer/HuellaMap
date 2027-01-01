mock_provider "aws" {
  override_during = plan

  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }

  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b"] }
  }

  mock_resource "aws_security_group" {
    defaults = { id = "sg-0123456789abcdef0" }
  }

  mock_resource "aws_db_instance" {
    defaults = { master_user_secret = [{ secret_arn = "arn:aws:secretsmanager:us-east-1:111111111111:secret:admin", secret_status = "active", kms_key_id = "key" }], address = "huellamap-qa-postgres.example.us-east-1.rds.amazonaws.com" }
  }

  mock_data "aws_subnet" {
    defaults = { vpc_id = "vpc-0123456789abcdef0", cidr_block = "10.20.0.0/24", availability_zone = "us-east-1a" }
  }

  mock_data "aws_caller_identity" {
    defaults = { account_id = "111111111111" }
  }

  mock_resource "aws_lb_target_group" {
    defaults = { arn = "arn:aws:elasticloadbalancing:us-east-1:111111111111:targetgroup/one/0123456789abcdef" }
  }

  mock_resource "aws_lambda_function" {
    defaults = { arn = "arn:aws:lambda:us-east-1:111111111111:function:huellamap-qa-image-cleaning" }
  }

  mock_resource "aws_sqs_queue" {
    defaults = { arn = "arn:aws:sqs:us-east-1:111111111111:one" }
  }

  mock_resource "aws_ecs_cluster" {
    defaults = { arn = "arn:aws:ecs:us-east-1:111111111111:cluster/one" }
  }

  mock_resource "aws_lb" {
    defaults = {
      arn      = "arn:aws:elasticloadbalancing:us-east-1:111111111111:loadbalancer/app/huellamap-qa/0123456789abcdef"
      dns_name = "internal-huellamap-qa-storage-broker.example"
    }
  }
}


override_data {
  target = module.storage_broker[0].data.aws_subnet.selected["primary"]
  values = {
    vpc_id               = "vpc-0123456789abcdef0"
    availability_zone_id = "use1-az1"
    cidr_block           = "10.20.0.0/24"
  }
}

override_data {
  target = module.storage_broker[0].data.aws_subnet.selected["secondary"]
  values = {
    vpc_id               = "vpc-0123456789abcdef0"
    availability_zone_id = "use1-az2"
    cidr_block           = "10.20.1.0/24"
  }
}

override_resource {
  target          = module.storage_broker[0].aws_security_group.nlb
  values          = { id = "sg-1123456789abcdef0" }
  override_during = plan
}

variables {
  environment          = "qa"
  expected_account_id  = "111111111111"
  vpc_cidr             = "10.20.0.0/16"
  public_subnet_cidrs  = ["10.20.0.0/24", "10.20.1.0/24"]
  private_subnet_cidrs = ["10.20.2.0/24", "10.20.3.0/24"]
  lb_https_enabled     = true
  lb_certificate_arn   = "arn:aws:acm:us-east-1:111111111111:certificate/example"
  photo_bucket_name    = "huellamap-qa-111111111111-photos"

  identity_ecs = {
    rds_ca_sha256         = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
    hostname              = "qa.example.org"
    execution_role_arn    = "arn:aws:iam::111111111111:role/LabRole"
    database_password_arn = "arn:aws:ssm:us-east-1:111111111111:parameter/huellamap/qa/identity-service/DB_PASSWORD"
  }

  postgres_rds = {
    engine_version = "16.16"
    instance_class = "db.t4g.micro"
  }

  reports_http_api = {
    issuer             = "https://qa.example.org/auth/realms/huellamap"
    origin_server_name = "qa.example.org"
  }

  reports_ecs_intermediary = {
    mode               = "intermediary"
    execution_role_arn = "arn:aws:iam::111111111111:role/ReportsExecution"
    desired_count      = 0
    intermediary = {
      origin            = "https://broker.qa.example.org:8443"
      security_group_id = "sg-1123456789abcdef0"
      renewer_image     = "111111111111.dkr.ecr.us-east-1.amazonaws.com/huellamap/reports-service@sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
      rds_ca_sha256     = "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"
    }
    environment = {
      REPORTS_DB_USER         = "reports"
      KAFKA_BOOTSTRAP_SERVERS = "127.0.0.1:1"
      OIDC_ISSUER_URI         = "https://qa.example.org/auth/realms/huellamap"
      OIDC_JWKS_URI           = "https://qa.example.org/auth/realms/huellamap/protocol/openid-connect/certs"
      N8N_ENABLED             = "false"
    }
    secrets = {
      for name in ["REPORTS_DB_PASSWORD", "BROKER_CLIENT_P12", "BROKER_STORE_PASSWORD", "BROKER_SERVER_CA", "BROKER_RENEWAL_CA"] :
      name => "arn:aws:ssm:us-east-1:111111111111:parameter/huellamap/qa/reports-service/ecs/${name}"
    }
  }

  academy_lab_role = true

  persistent = {
    vpc_id             = "vpc-0123456789abcdef0"
    public_subnet_ids  = ["subnet-00000000000000001", "subnet-00000000000000002"]
    private_subnet_ids = ["subnet-00000000000000003", "subnet-00000000000000004"]
    data_volume_id     = "vol-0123456789abcdef0"
    ecr_repository_urls = {
      for name in ["identity-service", "reports-service", "search-service", "analytics-service", "storage-renewer", "web", "map-service", "organization-service", "scraper-service", "enrichment-service", "deduplication-service", "scraper-image-lambda"] :
      name => "111111111111.dkr.ecr.us-east-1.amazonaws.com/huellamap/${name}"
    }
  }

  database_bootstrap = {
    execution_role_arn = "arn:aws:iam::111111111111:role/LabRole"
    rds_ca_sha256      = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
    extra_databases    = ["map", "organizations", "scraper"]
  }

  data_host = {
    private_ip            = "10.20.0.10"
    ami_id                = "ami-0123456789abcdef0"
    instance_profile_name = "LabInstanceProfile"
    rds_ca_sha256         = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
    messaging_role_arn    = "arn:aws:iam::111111111111:role/LabRole"
  }

  storage_broker = {
    ami_id                = "ami-0123456789abcdef0"
    instance_profile_name = "LabInstanceProfile"
    role_name             = "LabRole"
    renewer_image         = "111111111111.dkr.ecr.us-east-1.amazonaws.com/huellamap/storage-renewer@sha256:eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
  }

  projection_ecs = { for name in ["search", "map"] : name => {
    execution_role_arn   = "arn:aws:iam::111111111111:role/LabRole"
    database_user        = name
    database_secret_arn  = "arn:aws:ssm:us-east-1:111111111111:parameter/huellamap/qa/${name}/db-password"
    kafka_bootstrap      = "10.20.0.10:9094"
    cors_origins         = ["https://qa.example.org"]
    expose               = true
    elasticsearch_url    = name == "map" ? null : "https://10.20.0.10:9200"
    elasticsearch_user   = name == "map" ? null : "huellamap_search"
    elasticsearch_secret = name == "map" ? null : "arn:aws:ssm:us-east-1:111111111111:parameter/huellamap/qa/search/elasticsearch-password"
    kafka_tls = {
      ca_arn          = "arn:aws:ssm:us-east-1:111111111111:parameter/huellamap/qa/kafka/ca-pem"
      certificate_arn = "arn:aws:ssm:us-east-1:111111111111:parameter/huellamap/qa/kafka/${name}/certificate-pem"
      key_arn         = "arn:aws:ssm:us-east-1:111111111111:parameter/huellamap/qa/kafka/${name}/key-pem"
    }
  } }

  integration_ecs = {
    organization  = { execution_role_arn = "arn:aws:iam::111111111111:role/LabRole" }
    scraper       = { execution_role_arn = "arn:aws:iam::111111111111:role/LabRole" }
    enrichment    = { execution_role_arn = "arn:aws:iam::111111111111:role/LabRole" }
    deduplication = { execution_role_arn = "arn:aws:iam::111111111111:role/LabRole" }
  }
  image_lambda = { role_arn = "arn:aws:iam::111111111111:role/LabRole" }

  release_images = { for name in ["identity-service", "reports-service", "search-service", "map-service", "organization-service", "scraper-service", "enrichment-service", "deduplication-service", "scraper-image-lambda"] :
    name => "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  }
}

run "services_reuse_the_platform" {
  command = plan

  assert {
    condition = length([for task in [
      module.organization[0].task, module.scraper[0].task, module.enrichment[0].task, module.deduplication[0].task,
    ] : task if task.task_role_arn == null]) == 4
    error_message = "No task may have an AWS role."
  }
  assert {
    condition     = length(module.postgres_rds) == 1 && toset([for item in local.database_container["bootstrap"].environment : item.value if item.name == "EXTRA_DATABASES"]) == toset(["map organizations scraper"])
    error_message = "The new databases must be in the only RDS instance."
  }
  assert {
    condition = alltrue(flatten([for module_instance in [module.organization[0], module.scraper[0], module.enrichment[0], module.deduplication[0]] : [
      for container in jsondecode(module_instance.task.container_definitions) : [
        for item in container.environment : !can(regex("(?i)password|secret|:[^/@]+@", "${item.name}=${item.value}")) || item.name == "RDS_CA_SHA256"
      ]
    ]]))
    error_message = "Passwords must only be SSM references."
  }
  assert {
    condition = alltrue([for container in jsondecode(module.deduplication[0].task.container_definitions) :
      container.name == "migrate" || container.name == "storage-credentials" || contains([for item in container.environment : "${item.name}=${item.value}"], "AUTO_PUBLICATION_ENABLED=false")
    ])
    error_message = "Automatic publication must stay disabled."
  }
  assert {
    condition = toset([for container in jsondecode(module.scraper[0].task.container_definitions) : join(" ", container.command) if contains(["worker", "api", "migrate"], container.name)]) == toset([
      "python -m huellamap_scraper migrate", "python -m huellamap_scraper worker", "uvicorn huellamap_scraper.adapters.api:app --host 0.0.0.0 --port 8080",
    ])
    error_message = "The scraper only collects when its worker finds the request of an administrator."
  }
  assert {
    condition = alltrue([for container in jsondecode(module.scraper[0].task.container_definitions) :
      contains([for item in try(container.secrets, []) : item.name], "SOURCE_SESSION") == (container.name == "worker")
    ])
    error_message = "Only the worker may receive the session."
  }
  assert {
    condition = alltrue([for container in jsondecode(module.scraper[0].task.container_definitions) :
      container.name == "storage-credentials" || contains([for item in container.environment : "${item.name}=${item.value}"], "HUELLAMAP_OVERLAP_MINUTES=15")
    ])
    error_message = "The default overlap is 15 minutes."
  }
  assert {
    condition = alltrue([for container in jsondecode(module.scraper[0].task.container_definitions) :
      contains([for item in try(container.secrets, []) : item.name], "MQTT_URL") == (container.name == "worker")
    ])
    error_message = "Only the collection sends telemetry, and its address is a secret."
  }
  assert {
    condition     = aws_s3_bucket_notification.image["live"].lambda_function[0].filter_prefix == "incoming/"
    error_message = "The Lambda must not receive its own files."
  }
  assert {
    condition     = toset(keys(aws_lb_listener_rule.internal)) == toset(["organization-reports", "public-reports", "search"])
    error_message = "The internal listener must only have the calls between services."
  }
}

run "events_of_the_new_services" {
  command = plan
  variables {
    events = { outbox = true, map_consumer = true, external_reports = true, organization_batches = true }
  }
  assert {
    condition     = contains(keys(module.reports_ecs_intermediary[0].event_ports), "rabbitmq")
    error_message = "Reports must reach RabbitMQ only when it receives external posts."
  }
}

run "one_service_alone" {
  command = plan
  variables {
    integration_ecs = { enrichment = { execution_role_arn = "arn:aws:iam::111111111111:role/LabRole" } }
    image_lambda    = null
    projection_ecs  = {}
    release_images = { for name in ["identity-service", "reports-service", "enrichment-service"] :
      name => "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    }
  }
  assert {
    condition     = length(module.organization) == 0 && length(aws_lb_listener.internal) == 0 && length(aws_lambda_function.image) == 0
    error_message = "Each service must be independent."
  }
}

run "shared_roles_must_be_accepted" {
  command = plan
  variables {
    academy_lab_role = false
  }
  expect_failures = [terraform_data.academy_guard]
}

run "batches_need_organization" {
  command = plan
  variables {
    integration_ecs = { enrichment = { execution_role_arn = "arn:aws:iam::111111111111:role/LabRole" } }
    image_lambda    = null
    projection_ecs  = {}
    events          = { organization_batches = true }
    release_images = { for name in ["identity-service", "reports-service", "enrichment-service"] :
      name => "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    }
  }
  expect_failures = [terraform_data.events_guard]
}

run "an_image_without_digest_is_refused" {
  command = plan
  variables {
    release_images = { identity-service = "latest" }
  }
  expect_failures = [var.release_images]
}

run "metrics_are_off_by_default" {
  command = plan

  assert {
    condition = (
      length(aws_vpc_security_group_ingress_rule.observability) == 0 && length(aws_vpc_security_group_egress_rule.observability) == 0 &&
      !strcontains(module.organization[0].task.container_definitions, "OBS_PROMETHEUS_ENABLED") &&
      !strcontains(aws_ecs_task_definition.realm["live"].container_definitions, "observability/client-secret")
    )
    error_message = "Without the flag, no rule, variable or secret of the metrics may appear."
  }
}

run "metrics_only_open_the_tasks_to_the_data_host" {
  command = plan

  variables {
    observability = true
  }

  assert {
    condition = (
      toset(keys(aws_vpc_security_group_ingress_rule.observability)) == setunion(["identity", "reports", "organization", "scraper", "enrichment", "deduplication"], keys(var.projection_ecs)) &&
      alltrue([for name, rule in aws_vpc_security_group_ingress_rule.observability :
      rule.cidr_ipv4 == null && rule.referenced_security_group_id != null && rule.from_port == (name == "identity" ? 9000 : 8080) && rule.to_port == rule.from_port])
    )
    error_message = "Each task accepts one port, and only from the security group of the data host."
  }
  assert {
    condition = (
      strcontains(module.organization[0].task.container_definitions, "OBS_PROMETHEUS_ENABLED") &&
      strcontains(aws_ecs_task_definition.realm["live"].container_definitions, "parameter/huellamap/qa/observability/client-secret")
    )
    error_message = "The flag enables the metrics of the services and the account that reads them."
  }
}
