mock_provider "aws" {}

variables {
  service             = "analytics"
  name                = "huellamap-qa-analytics"
  region              = "us-east-1"
  cluster_arn         = "arn:aws:ecs:us-east-1:123456789012:cluster/existing"
  repository_url      = "123456789012.dkr.ecr.us-east-1.amazonaws.com/huellamap/analytics-service"
  vpc_id              = "vpc-00000000000000001"
  subnet_ids          = ["subnet-00000000000000001"]
  origin_listener_arn = "arn:aws:elasticloadbalancing:us-east-1:123456789012:listener/app/example/1111111111111111/2222222222222222"
  origin_sg_id        = "sg-00000000000000001"
  rds_sg_id           = "sg-00000000000000002"
  data_sg_id          = "sg-00000000000000003"
  rds_host            = "db.example.test"
  issuer              = "https://qa.example.test/auth/realms/huellamap"
  kafka_port          = 9092
  paths               = ["/api/analytics/reports/summary"]
  tags                = {}

  config = {
    image_digest        = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    execution_role_arn  = "arn:aws:iam::123456789012:role/existing-execution-role"
    database_user       = "analytics"
    database_secret_arn = "arn:aws:ssm:us-east-1:123456789012:parameter/huellamap/qa/analytics/db-password"
    kafka_bootstrap     = "kafka.example.test:9092"
    cors_origins        = ["https://qa.example.test"]
    desired_count       = 1
    cpu                 = 512
    memory              = 2048
  }
}

run "analytics_isolation_and_artifact" {
  command = plan

  assert {
    condition = (
      aws_ecs_task_definition.this.task_role_arn == null &&
      length(local.secrets) == 1 &&
      local.environments.OIDC_AUDIENCES == "analytics-service" &&
      local.environments.ANALYTICS_CONSUMER_ENABLED == "false" &&
      strcontains(local.environments.ANALYTICS_DB_URL, "sslmode=verify-full") &&
      aws_vpc_security_group_ingress_rule.task_from_origin.referenced_security_group_id == var.origin_sg_id &&
      aws_lb_target_group.this.target_type == "ip" &&
      one(aws_lb_target_group.this.health_check).path == "/actuator/health/readiness" &&
      aws_lb_listener_rule.this["/api/analytics/reports/summary"].priority == 251 &&
      length(aws_vpc_security_group_egress_rule.task_to_data) == 1
    )
    error_message = "Use service-scoped runtime credentials and only private ALB ingress for Analytics."
  }
}

run "search_uses_valid_isolated_generation" {
  command = plan

  variables {
    service = "search"
    name    = "huellamap-qa-search"
    paths   = ["/api/search/reports"]
    config = merge(var.config, {
      database_user        = "search"
      database_secret_arn  = "arn:aws:ssm:us-east-1:123456789012:parameter/huellamap/qa/search/db-password"
      elasticsearch_url    = "https://10.10.10.10:9201"
      elasticsearch_user   = "huellamap_qa_projection_search"
      elasticsearch_secret = "arn:aws:ssm:us-east-1:123456789012:parameter/huellamap/qa/search/elasticsearch-password"
      elasticsearch_ca_arn = "arn:aws:ssm:us-east-1:123456789012:parameter/huellamap/qa/search/elasticsearch-ca-pem"
      elasticsearch_port   = 9201
    })
  }

  assert {
    condition = (
      local.environments.SEARCH_INDEX_INITIAL == "huellamap-reports-qa-search-v1" &&
      local.environments.SEARCH_INDEX_READ_ALIAS == "huellamap-qa-search-reports" &&
      local.environments.SEARCH_CONSUMER_ENABLED == "false"
    )
    error_message = "The Search generation must satisfy ProjectionTarget without widening the alias scope or enabling consumers."
  }
}

run "kafka_mutual_tls_uses_ssm_material_and_tls_port" {
  command = plan

  variables {
    config = {
      image_digest        = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      execution_role_arn  = "arn:aws:iam::123456789012:role/existing-execution-role"
      database_user       = "analytics"
      database_secret_arn = "arn:aws:ssm:us-east-1:123456789012:parameter/huellamap/qa/analytics/db-password"
      kafka_bootstrap     = "kafka.example.test:9094"
      cors_origins        = ["https://qa.example.test"]
      desired_count       = 1
      cpu                 = 512
      memory              = 2048
      kafka_tls = {
        ca_arn          = "arn:aws:ssm:us-east-1:123456789012:parameter/huellamap/qa/kafka/ca-pem"
        certificate_arn = "arn:aws:ssm:us-east-1:123456789012:parameter/huellamap/qa/kafka/analytics/certificate-pem"
        key_arn         = "arn:aws:ssm:us-east-1:123456789012:parameter/huellamap/qa/kafka/analytics/key-pem"
      }
    }
  }

  assert {
    condition = (
      local.environments.SPRING_KAFKA_SECURITY_PROTOCOL == "SSL" &&
      local.environments.ANALYTICS_CONSUMER_ENABLED == "false" &&
      local.secrets.SPRING_KAFKA_SSL_KEY_STORE_KEY == "arn:aws:ssm:us-east-1:123456789012:parameter/huellamap/qa/kafka/analytics/key-pem" &&
      !contains(keys(local.environments), "SPRING_KAFKA_SSL_KEY_STORE_KEY") &&
      aws_vpc_security_group_egress_rule.task_to_data["kafka"].from_port == 9094 &&
      length(local.secrets) == 4
    )
    error_message = "Kafka mutual TLS must come from SSM secrets, keep consumers paused and use only the TLS port."
  }
}
