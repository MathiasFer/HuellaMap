# Services of HM-68: Organization, Scraper, Enrichment and Deduplication. Map is another projection (projections.tf).
# Nothing here exists by default, and each service is added on its own. What they keep is in RDS, in the volume of the data
# host, in the existing private bucket and in Supabase, so a teardown of this stack loses nothing.
variable "integration_ecs" {
  description = "Services of HM-68 to run. The sizes are optional. The secrets have fixed names under /<project>/<environment>/."
  type = map(object({
    execution_role_arn = string
    cpu                = optional(number)
    memory             = optional(number)
    desired_count      = optional(number, 1)
    # Scraper: first day that it reads, with its time zone.
    start_at = optional(string)
  }))
  default = {}

  validation {
    condition     = length(setsubtract(keys(var.integration_ecs), ["organization", "scraper", "enrichment", "deduplication"])) == 0
    error_message = "Use organization, scraper, enrichment or deduplication."
  }
  validation {
    condition     = alltrue([for name, config in var.integration_ecs : name != "scraper" || can(formatdate("YYYY", config.start_at))])
    error_message = "The scraper needs start_at with a time zone, for example 2027-01-04T00:00:00-05:00."
  }
}

variable "scraper_schedule" {
  description = "Periodic run of the scraper. Disabled unless enabled is true: it reads external sources with a session of a person."
  type = object({
    scheduler_role_arn = string
    expression         = optional(string, "rate(6 hours)")
    enabled            = optional(bool, false)
  })
  default = null
}

variable "enrichment_provider" {
  description = "Model of Enrichment. groq needs its key in SSM. local-rules uses no model."
  type        = string
  default     = "local-rules"
  validation {
    condition     = contains(["groq", "local-rules"], var.enrichment_provider)
    error_message = "Use groq or local-rules."
  }
}

locals {
  integration      = var.integration_ecs
  integration_ssm  = "arn:aws:ssm:${var.aws_region}:${var.expected_account_id}:parameter/${var.project_name}/${var.environment}"
  integration_name = { for name in ["organization", "scraper", "enrichment", "deduplication"] : name => "${var.project_name}-${var.environment}-${name}" }
  integration_image = { for name in keys(local.integration) :
    name => "${try(local.repository_urls["${name}-service"], "")}@${lookup(var.release_images, "${name}-service", "")}"
  }
  data_ip  = try(var.data_host.private_ip, "")
  data_sg  = module.security.data_security_group_id
  data_ca  = "${local.integration_ssm}/kafka/ca-pem"
  rds_sg   = one(module.postgres_rds[*].security_group_id)
  rds_host = one(module.postgres_rds[*].address)
  rds_ca = {
    RDS_CA_URL    = "https://truststore.pki.rds.amazonaws.com/${var.aws_region}/${var.aws_region}-bundle.pem"
    RDS_CA_SHA256 = try(var.database_bootstrap.rds_ca_sha256, "")
  }
  issuer = try(var.reports_http_api.issuer, "")
  # Names of HM-53, with the environment as namespace (infrastructure/rabbitmq/topology.py).
  queue = {
    work  = "${var.environment}.work"
    delay = "${var.environment}.delay"
    dead  = "${var.environment}.dead"
  }
  storage_sidecar = { for name in ["organization", "scraper", "enrichment", "deduplication"] : name => {
    image           = try(var.storage_broker.renewer_image, "")
    url             = "https://${local.data_ip}:8443/storage-credentials"
    ca_arn          = local.data_ca
    certificate_arn = "${local.integration_ssm}/kafka/${name}/certificate-pem"
    key_arn         = "${local.integration_ssm}/kafka/${name}/key-pem"
  } }
  data_peer = { for name, port in { kafka = 9094, rabbitmq = 5671, mongodb = 27017, storage = 8443, mqtt = 8883 } : name => {
    security_group_id = local.data_sg
    port              = port
  } }
  private_http = {
    listener_arn      = one(module.reports_http_api[*].origin_listener_arn)
    security_group_id = one(module.reports_http_api[*].origin_security_group_id)
  }
  # The services call each other here. The load balancer is private and only accepts the groups of these tasks.
  internal_url  = "http://${coalesce(one(module.reports_http_api[*].origin_dns_name), "missing")}:8081"
  internal_peer = { security_group_id = one(module.reports_http_api[*].origin_security_group_id), port = 8081 }
}

resource "terraform_data" "integration_guard" {
  count = length(local.integration) == 0 ? 0 : 1

  lifecycle {
    precondition {
      condition = (
        var.environment == "qa" && var.reports_http_api != null && var.reports_ecs_intermediary != null &&
        var.postgres_rds != null && var.database_bootstrap != null && var.storage_broker != null &&
        var.photo_bucket_name != null && try(var.data_host.messaging_role_arn != null, false)
      )
      error_message = "The services of HM-68 are only for QA, and need RDS, its bootstrap, the data host with messaging, the storage broker image, Reports and the HTTP API."
    }
    precondition {
      condition = alltrue([for name, config in local.integration :
        startswith(config.execution_role_arn, "arn:aws:iam::${var.expected_account_id}:role/") && contains(keys(local.repository_urls), "${name}-service")
      ])
      error_message = "Each service needs its registry and an execution role of the same account."
    }
    precondition {
      condition = alltrue([for name, database in { organization = "organizations", scraper = "scraper" } :
        !contains(keys(local.integration), name) || contains(try(var.database_bootstrap.extra_databases, []), database)
      ])
      error_message = "Add the databases of Organization and Scraper to database_bootstrap.extra_databases."
    }
    precondition {
      condition     = !contains(keys(local.integration), "organization") || contains(keys(var.projection_ecs), "search")
      error_message = "The exports of Organization read the public API of Search."
    }
  }
}

module "organization" {
  count  = contains(keys(local.integration), "organization") ? 1 : 0
  source = "../../modules/service-ecs"

  name               = local.integration_name["organization"]
  region             = var.aws_region
  cluster_arn        = one(module.reports_ecs_intermediary[*].cluster_arn)
  vpc_id             = local.network.vpc_id
  subnet_ids         = local.network.public_subnet_ids
  execution_role_arn = local.integration["organization"].execution_role_arn
  cpu                = coalesce(local.integration["organization"].cpu, 512)
  memory             = coalesce(local.integration["organization"].memory, 2048)
  desired_count      = local.integration["organization"].desired_count
  storage            = local.storage_sidecar["organization"]
  tags               = var.extra_tags

  containers = [{
    name  = "organization"
    image = local.integration_image["organization"]
    http  = true
    environment = {
      ORGANIZATION_DB_URL             = "jdbc:postgresql://${local.rds_host}:5432/organizations?sslmode=verify-full&sslrootcert=/app/rds/bundle.pem"
      ORGANIZATION_DB_USER            = "organizations"
      DB_POOL_SIZE                    = "5"
      ORGANIZATION_SWAGGER_UI_ENABLED = "false"
      ORGANIZATION_S3_BUCKET          = var.photo_bucket_name
      AWS_REGION                      = var.aws_region
      SPRING_RABBITMQ_SSL_BUNDLE      = "broker"
      BATCH_INGESTION_ENABLED         = tostring(var.events.organization_batches)
      BATCH_EXCHANGE                  = local.queue.work
      BATCH_ROUTING_KEY               = "organization.batch.requested"
      BATCH_QUEUE                     = "${var.environment}.organization.work"
      REPORTS_API_URL                 = local.internal_url
      SEARCH_API_URL                  = local.internal_url
      PUBLIC_WEB_URL                  = "https://${local.qa_identity_origin}"
      SERVICE_TOKEN_URL               = "${local.issuer}/protocol/openid-connect/token"
      SERVICE_CLIENT_ID               = "organization-service"
      OIDC_ISSUER_URI                 = local.issuer
      OIDC_AUDIENCES                  = "organization-service"
      API_CORS_ORIGINS                = "https://${local.qa_identity_origin}"
    }
    secrets = {
      ORGANIZATION_DB_PASSWORD                            = "${local.integration_ssm}/organization/db-password"
      RABBITMQ_URL                                        = "${local.integration_ssm}/rabbitmq/organization/url"
      SPRING_SSL_BUNDLE_PEM_BROKER_TRUSTSTORE_CERTIFICATE = local.data_ca
      SERVICE_CLIENT_SECRET                               = "${local.integration_ssm}/organization/service-client-secret"
      WEBHOOK_MASTER_KEY                                  = "${local.integration_ssm}/organization/webhook-master-key"
    }
  }]
  peers = {
    rds      = { security_group_id = local.rds_sg, port = 5432 }
    rabbitmq = local.data_peer.rabbitmq
    storage  = local.data_peer.storage
    services = local.internal_peer
  }
  http = merge(local.private_http, {
    health_path = "/actuator/health/readiness"
    rules = {
      # A rule of the load balancer admits five values, so the four methods need two.
      "270" = { paths = ["/api/organizations", "/api/organizations/*"], methods = ["GET", "POST", "PUT"] }
      "271" = { paths = ["/api/organizations", "/api/organizations/*"], methods = ["DELETE"] }
    }
  })

  depends_on = [terraform_data.account_guard, terraform_data.integration_guard]
}

# It runs by schedule or by hand and then stops, so it costs nothing in between. Its status API has no authorization and is
# not deployed. The session and the list of authorized sources are secrets that the owner stores.
module "scraper" {
  count  = contains(keys(local.integration), "scraper") ? 1 : 0
  source = "../../modules/service-ecs"

  name               = local.integration_name["scraper"]
  region             = var.aws_region
  cluster_arn        = one(module.reports_ecs_intermediary[*].cluster_arn)
  vpc_id             = local.network.vpc_id
  subnet_ids         = local.network.public_subnet_ids
  execution_role_arn = local.integration["scraper"].execution_role_arn
  cpu                = coalesce(local.integration["scraper"].cpu, 1024)
  memory             = coalesce(local.integration["scraper"].memory, 3072)
  storage            = local.storage_sidecar["scraper"]
  tags               = var.extra_tags

  containers = [for name, extra in {
    migrate = { command = ["python", "-m", "huellamap_scraper", "migrate"], essential = false, after = null, secrets = {} }
    collect = { command = ["python", "-m", "huellamap_scraper", "collect", "--headless"], essential = true, after = "migrate", secrets = {
      SOURCE_SESSION = "${local.integration_ssm}/scraper/session"
      SOURCE_LIST    = "${local.integration_ssm}/scraper/sources"
      MQTT_URL       = "${local.integration_ssm}/mqtt/scraper/url"
    } }
    } : {
    name      = name
    image     = local.integration_image["scraper"]
    launch    = true
    command   = extra.command
    essential = extra.essential
    after     = extra.after
    environment = merge(local.rds_ca, {
      DATABASE_HOST          = local.rds_host
      DATABASE_NAME          = "scraper"
      DATABASE_USER          = "scraper"
      S3_BUCKET              = var.photo_bucket_name
      AWS_DEFAULT_REGION     = var.aws_region
      EVENT_EXCHANGE         = local.queue.work
      EVENT_ROUTING_KEY      = "post.collected"
      HUELLAMAP_START_AT     = local.integration["scraper"].start_at
      HUELLAMAP_COOKIES_FILE = "/tmp/cookies.json"
      HUELLAMAP_SOURCES_FILE = "/tmp/sources.json"
    })
    secrets = merge(extra.secrets, {
      DATABASE_PASSWORD = "${local.integration_ssm}/scraper/db-password"
      RABBITMQ_URL      = "${local.integration_ssm}/rabbitmq/scraper/url"
      DATA_CA           = local.data_ca
    })
  }]
  peers = {
    rds      = { security_group_id = local.rds_sg, port = 5432 }
    rabbitmq = local.data_peer.rabbitmq
    storage  = local.data_peer.storage
    mqtt     = local.data_peer.mqtt
  }

  depends_on = [terraform_data.account_guard, terraform_data.integration_guard]
}

module "enrichment" {
  count  = contains(keys(local.integration), "enrichment") ? 1 : 0
  source = "../../modules/service-ecs"

  name               = local.integration_name["enrichment"]
  region             = var.aws_region
  cluster_arn        = one(module.reports_ecs_intermediary[*].cluster_arn)
  vpc_id             = local.network.vpc_id
  subnet_ids         = local.network.public_subnet_ids
  execution_role_arn = local.integration["enrichment"].execution_role_arn
  cpu                = coalesce(local.integration["enrichment"].cpu, 512)
  memory             = coalesce(local.integration["enrichment"].memory, 1024)
  desired_count      = local.integration["enrichment"].desired_count
  storage            = local.storage_sidecar["enrichment"]
  tags               = var.extra_tags

  containers = [for name, command in {
    worker = ["python", "-m", "enrichment"]
    api    = ["uvicorn", "enrichment.api:app", "--host", "0.0.0.0", "--port", "8080"]
    } : {
    name    = name
    image   = local.integration_image["enrichment"]
    launch  = true
    command = command
    http    = name == "api"
    environment = {
      MODEL_PROVIDER     = var.enrichment_provider
      S3_BUCKET          = var.photo_bucket_name
      AWS_DEFAULT_REGION = var.aws_region
      ENRICHMENT_QUEUE   = "${var.environment}.enrichment.work"
      RETRY_ROUTE        = "${local.queue.delay}:enrichment.retry"
      WAIT_ROUTE         = "${local.queue.delay}:enrichment.wait"
      DEAD_LETTER_ROUTE  = "${local.queue.dead}:enrichment"
      ENRICHED_ROUTE     = "${local.queue.work}:post.enriched"
      OIDC_ISSUER_URI    = local.issuer
      OIDC_AUDIENCE      = "enrichment-service"
    }
    secrets = merge({
      MONGODB_URL = "${local.integration_ssm}/mongodb/enrichment/url"
      DATA_CA     = local.data_ca
      }, name != "worker" ? {} : merge({ RABBITMQ_URL = "${local.integration_ssm}/rabbitmq/enrichment/url" },
    var.enrichment_provider == "groq" ? { GROQ_API_KEY = "${local.integration_ssm}/enrichment/groq-api-key" } : {}))
  }]
  peers = {
    rabbitmq = local.data_peer.rabbitmq
    mongodb  = local.data_peer.mongodb
    storage  = local.data_peer.storage
  }
  http = merge(local.private_http, {
    health_path = "/health/ready"
    rules       = { "280" = { paths = ["/api/enrichment/posts", "/api/enrichment/posts/*"], methods = ["GET"] } }
  })

  depends_on = [terraform_data.account_guard, terraform_data.integration_guard]
}

# Its data is in Supabase with pgvector, outside AWS. The two addresses and the public CA of the project are secrets that the
# owner stores: "url" is the transaction pooler, and "migration-url" the session pooler, because the direct one needs IPv6.
module "deduplication" {
  count  = contains(keys(local.integration), "deduplication") ? 1 : 0
  source = "../../modules/service-ecs"

  name               = local.integration_name["deduplication"]
  region             = var.aws_region
  cluster_arn        = one(module.reports_ecs_intermediary[*].cluster_arn)
  vpc_id             = local.network.vpc_id
  subnet_ids         = local.network.public_subnet_ids
  execution_role_arn = local.integration["deduplication"].execution_role_arn
  cpu                = coalesce(local.integration["deduplication"].cpu, 1024)
  memory             = coalesce(local.integration["deduplication"].memory, 3072)
  desired_count      = local.integration["deduplication"].desired_count
  storage            = local.storage_sidecar["deduplication"]
  public_ports       = [443, 5432, 6543]
  tags               = var.extra_tags

  containers = [for name, command in {
    migrate = ["python", "-m", "dedup", "migrate"]
    posts   = ["python", "-m", "dedup", "posts"]
    reports = ["python", "-m", "dedup", "reports"]
    api     = ["uvicorn", "dedup.api:app", "--host", "0.0.0.0", "--port", "8080"]
    } : {
    name      = name
    image     = local.integration_image["deduplication"]
    launch    = true
    command   = command
    http      = name == "api"
    essential = name != "migrate"
    after     = name == "migrate" ? null : "migrate"
    environment = name == "migrate" ? {} : merge({
      AWS_DEFAULT_REGION       = var.aws_region
      OIDC_ISSUER_URI          = local.issuer
      OIDC_AUDIENCE            = "deduplication-service"
      AUTO_PUBLICATION_ENABLED = "false"
      }, name == "api" ? {} : {
      S3_BUCKET           = var.photo_bucket_name
      DEDUPLICATION_QUEUE = "${var.environment}.deduplication.work"
      RETRY_ROUTE         = "${local.queue.delay}:deduplication.retry"
      DEAD_LETTER_ROUTE   = "${local.queue.dead}:deduplication"
      ASSESSED_ROUTE      = "${local.queue.work}:post.assessed"
      REPORTS_API_URL     = local.internal_url
      REPORTS_IMAGE_HOSTS = "${coalesce(var.photo_bucket_name, "missing")}.s3.${var.aws_region}.amazonaws.com"
      }, name != "reports" ? {} : {
      KAFKA_BOOTSTRAP_SERVERS    = "${local.data_ip}:9094"
      KAFKA_SECURITY_PROTOCOL    = "SSL"
      KAFKA_SSL_CA_FILE          = "/tmp/data-ca.pem"
      KAFKA_SSL_CERTIFICATE_FILE = "/tmp/kafka.pem"
      KAFKA_SSL_KEY_FILE         = "/tmp/kafka.key"
      REPORTS_KAFKA_TOPIC        = "reports.events"
    })
    secrets = merge({
      DATABASE_URL = "${local.integration_ssm}/deduplication/${name == "migrate" ? "migration-url" : "url"}"
      DATABASE_CA  = "${local.integration_ssm}/deduplication/database-ca-pem"
      DATA_CA      = local.data_ca
      }, !contains(["posts", "reports"], name) ? {} : {
      RABBITMQ_URL = "${local.integration_ssm}/rabbitmq/deduplication/url"
      }, name != "reports" ? {} : {
      KAFKA_CERTIFICATE = "${local.integration_ssm}/kafka/deduplication/certificate-pem"
      KAFKA_KEY         = "${local.integration_ssm}/kafka/deduplication/key-pem"
    })
  }]
  peers = {
    rabbitmq = local.data_peer.rabbitmq
    kafka    = local.data_peer.kafka
    storage  = local.data_peer.storage
    services = local.internal_peer
  }
  http = merge(local.private_http, {
    health_path = "/health/ready"
    rules       = { "281" = { paths = ["/api/deduplication/assessments", "/api/deduplication/assessments/*"], methods = ["GET"] } }
  })

  depends_on = [terraform_data.account_guard, terraform_data.integration_guard]
}

# Calls between services. It is a second listener of the private load balancer, with only the operations that they use.
# The hop to the tasks is already plain HTTP inside the VPC; the public name is not valid here because it leads to the
# public load balancer, which hides the operation of the organizations.
locals {
  internal_calls = length(setintersection(keys(local.integration), ["organization", "deduplication"])) == 0 ? {} : { live = true }
  internal_rules = length(local.internal_calls) == 0 ? {} : {
    organization-reports = { priority = 10, target = one(module.reports_ecs_intermediary[*].private_target_group_arn), methods = ["POST"], paths = ["/api/reports/organization-reports"] }
    public-reports       = { priority = 20, target = one(module.reports_ecs_intermediary[*].private_target_group_arn), methods = ["GET"], paths = ["/api/reports/*/images/*/public-url", "/api/geocoding/search"] }
    search               = { priority = 30, target = try(module.projection_ecs["search"].deployment.target_group_arn, null), methods = ["GET"], paths = ["/api/search/reports"] }
  }
}

resource "aws_lb_listener" "internal" {
  for_each          = local.internal_calls
  load_balancer_arn = one(module.reports_http_api[*].origin_arn)
  port              = 8081
  protocol          = "HTTP"
  tags              = var.extra_tags

  default_action {
    type = "fixed-response"
    fixed_response {
      content_type = "text/plain"
      status_code  = "404"
    }
  }
}

resource "aws_lb_listener_rule" "internal" {
  for_each     = { for name, rule in local.internal_rules : name => rule if name != "search" || contains(keys(var.projection_ecs), "search") }
  listener_arn = aws_lb_listener.internal["live"].arn
  priority     = each.value.priority
  tags         = var.extra_tags

  action {
    type             = "forward"
    target_group_arn = each.value.target
  }
  condition {
    path_pattern { values = each.value.paths }
  }
  condition {
    http_request_method { values = each.value.methods }
  }
}

resource "aws_scheduler_schedule" "scraper" {
  count                        = var.scraper_schedule == null ? 0 : 1
  name                         = local.integration_name["scraper"]
  description                  = "Collects the authorized public sources"
  schedule_expression          = var.scraper_schedule.expression
  schedule_expression_timezone = "America/Guayaquil"
  state                        = var.scraper_schedule.enabled ? "ENABLED" : "DISABLED"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = one(module.reports_ecs_intermediary[*].cluster_arn)
    role_arn = var.scraper_schedule.scheduler_role_arn

    ecs_parameters {
      task_definition_arn = one(module.scraper[*].task_definition_arn)
      launch_type         = "FARGATE"
      network_configuration {
        subnets          = local.network.public_subnet_ids
        security_groups  = module.scraper[*].security_group_id
        assign_public_ip = true
      }
    }

    # A run that could not start is lost: the next one continues from the checkpoint.
    retry_policy {
      maximum_retry_attempts       = 2
      maximum_event_age_in_seconds = 900
    }
  }

  lifecycle {
    precondition {
      condition = (
        contains(keys(local.integration), "scraper") && startswith(var.scraper_schedule.scheduler_role_arn, "arn:aws:iam::${var.expected_account_id}:role/")
      )
      error_message = "The schedule needs the scraper and a role of the same account."
    }
  }
}

output "integration_ecs" {
  description = "Deployments of the services of HM-68, and what is needed to run the scraper by hand."
  value = length(local.integration) == 0 ? null : merge(
    { for name, module_instance in { organization = module.organization, enrichment = module.enrichment, deduplication = module.deduplication } :
    name => module_instance[0].deployment if length(module_instance) == 1 },
    length(module.scraper) == 0 ? {} : { scraper = {
      cluster         = one(module.reports_ecs_intermediary[*].cluster_arn)
      task_definition = module.scraper[0].task_definition_arn
      subnets         = local.network.public_subnet_ids
      security_group  = module.scraper[0].security_group_id
    } },
  )
}
