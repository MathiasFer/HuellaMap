environment  = "qa"
aws_region   = "us-east-1"
project_name = "huellamap"

expected_account_id = "485209667102"

vpc_cidr             = "10.10.0.0/16"
public_subnet_cidrs  = ["10.10.0.0/20", "10.10.16.0/20"]
private_subnet_cidrs = ["10.10.32.0/20", "10.10.48.0/20"]

az_count           = 2
availability_zones = []

enable_s3_gateway_endpoint = false

alb_ingress_cidr_blocks = ["0.0.0.0/0"]
alb_listener_ports      = [80, 443]
app_ports               = [8080]
data_ports              = [5432, 9200, 9092, 8443]
app_egress_cidr_blocks  = ["0.0.0.0/0"]

# HM-20 Stage A: compute exists and registers with the target group, but the
# listener keeps answering the fixed HTTP 200 until Stage B verifies healthy
# targets and switches lb_default_action to "forward".
lb_default_action  = "forward"
lb_https_enabled   = true
lb_certificate_arn = "arn:aws:acm:us-east-1:485209667102:certificate/8f1639a8-7caa-4541-a536-dc5191a263f3"

# Update only after testing an encrypted replacement launch in QA.
compute_ami_id                 = "ami-000d209a4fc9822c4"
compute_instance_type          = "t3.small"
compute_min_size               = 1
compute_desired_capacity       = 1
compute_max_size               = 2
compute_target_cpu_utilization = 65

data_private_ip = "10.10.10.10"

extra_tags = {
  Ticket = "HM-16"
  Sprint = "Sprint-1"
}

# Keep the isolated HM-36 pilot in Terraform state without running tasks.
reports_ecs = {
  desired_count         = 0
  parked_command_sha256 = "2bd37fdf186131cae1405521a0452fb94b524cf1889952ba79ae852000f96c1a"
  mode                  = "synthetic"
  image_digest          = "sha256:8ab55d2e4ce92dc6c14ffd8b41637964e7d039c0a4b04b43c6142ed147d65438"
  execution_role_arn    = "arn:aws:iam::485209667102:role/LabRole"
}

# Preserve the deployed internal API Gateway pilot in ordinary QA plans.
reports_http_api = {
  issuer             = "https://qa.huellamap.dynv6.net/auth/realms/huellamap"
  origin_server_name = "qa.huellamap.dynv6.net"
}

# Shared QA application pilot cluster. Disposable workloads are parked by default.
identity_ecs_pilot = {
  use_rds         = true
  identity_digest = "sha256:f90257c0df97e1d3db6841044631dbfbae899743196e92af211edc23f6bc8c0c"
  postgres_digest = "sha256:a0aa83bb6b608d6d3471e79745b6be0fd25f09d1ae6a2ad87bb4b0074816ffbf"
  desired_count   = 0
  private_https   = true
}

reports_real_pilot = {
  use_rds       = true
  image_digest  = "sha256:271a2f0ce396560359ff32c814212dc2796d1f8a0d866b292869da7ab9206127"
  desired_count = 0
}

# Private migration target. Existing application connection settings stay in place.
# Private n8n migration access from the QA data host.
postgres_rds_rehearsal_from_data_host = true

postgres_rds = {
  engine_version = "16.16"
  instance_class = "db.t4g.small"
}

# Live Identity runs independently on ECS. Reports and the frontend remain on EC2.
identity_qa_ecs = {
  digest        = "sha256:6c877ced4d2cfa9d4b36447740668a7d05a616d887078d17e02da62aa6316ecf"
  rds_ca_sha256 = "b1711d12bae51838581281e23b6cb97b1074016873b4dafc80ed14002462dd77"
  desired_count = 1
  forward_auth  = true
}

# Keep the independently deployed QA intermediary managed across subsequent plans.
qa_reports_broker = true

reports_ecs_intermediary = {
  desired_count = 1
  environment = {
    KAFKA_BOOTSTRAP_SERVERS = "127.0.0.1:1"
    N8N_ENABLED             = "false"
    OIDC_AUDIENCE           = "reports-service"
    OIDC_ISSUER_URI         = "https://qa.huellamap.dynv6.net/auth/realms/huellamap"
    OIDC_JWKS_URI           = "https://qa.huellamap.dynv6.net/auth/realms/huellamap/protocol/openid-connect/certs"
    REPORTS_DB_URL          = "jdbc:postgresql://huellamap-qa-postgres.cqarz6u49ade.us-east-1.rds.amazonaws.com:5432/reports?sslmode=verify-full&sslrootcert=/tmp/reports-rds.pem"
    REPORTS_DB_USER         = "reports"
    # Host of the URLs the QA storage broker presigns (virtual-hosted, us-east-1) for its only bucket.
    REPORTS_STORAGE_BROKER_SIGNING_HOST = "huellamap-reports-qa-485209667102.s3.us-east-1.amazonaws.com"
  }
  execution_role_arn = "arn:aws:iam::485209667102:role/LabRole"
  forward_reports    = true
  image_digest       = "sha256:c07d84fc628a92679cec0b167d2ccc4f1f79ed10d69cb0408f4fa401459e5228"
  intermediary = {
    origin                = "https://huellamap-qa-reports-broker-439f90acf9ef90e6.elb.us-east-1.amazonaws.com:8443"
    rds_ca_sha256         = "b1711d12bae51838581281e23b6cb97b1074016873b4dafc80ed14002462dd77"
    rds_security_group_id = "sg-07c77796530ecd798"
    renewer_image         = "485209667102.dkr.ecr.us-east-1.amazonaws.com/huellamap/reports-service@sha256:8a7c0709b6d84fef7a23ca666dc7169838ebc4b44d9bf643c927aeb60e61921d"
    security_group_id     = "sg-0a3421a01d0789178"
  }
  mode = "intermediary"
  secrets = {
    BROKER_CLIENT_P12     = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/reports-service/ecs/BROKER_CLIENT_P12"
    BROKER_RENEWAL_CA     = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/reports-service/ecs/BROKER_RENEWAL_CA"
    BROKER_SERVER_CA      = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/reports-service/ecs/BROKER_SERVER_CA"
    BROKER_STORE_PASSWORD = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/reports-service/ecs/BROKER_STORE_PASSWORD"
    REPORTS_DB_PASSWORD   = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/rds/cutover/reports/DB_PASSWORD"
  }
}

# Retain immutable projection artifacts in the existing QA registry.
ecr_repositories = {
  identity-service  = {}
  reports-service   = {}
  search-service    = {}
  analytics-service = {}
}

# Deployed dark QA services. Keep consumers and public route exposure disabled.
projection_ecs = {
  search = {
    image_digest        = "sha256:a30bddb95266ed9183f828729da7b9bfcb4f58cbfcd04d9a1960ed91b1b3bb5d"
    execution_role_arn  = "arn:aws:iam::485209667102:role/LabRole"
    database_user       = "search"
    database_secret_arn = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/search/db-password"
    kafka_bootstrap     = "10.10.10.10:9094"
    kafka_tls = {
      ca_arn          = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/kafka/ca-pem"
      certificate_arn = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/kafka/search/certificate-pem"
      key_arn         = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/kafka/search/key-pem"
    }
    cors_origins         = ["https://qa.huellamap.dynv6.net"]
    elasticsearch_url    = "https://10.10.10.10:9201"
    elasticsearch_port   = 9201
    elasticsearch_user   = "huellamap_qa_projection_search"
    elasticsearch_secret = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/search/elasticsearch-password"
    elasticsearch_ca_arn = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/search/elasticsearch-ca-pem"
    expose               = false
    desired_count        = 1
  }
  analytics = {
    image_digest        = "sha256:dd4f0ec1321516b0d2897a274ba5e6aaac622f4ce3b7401638029c8e269f2333"
    execution_role_arn  = "arn:aws:iam::485209667102:role/LabRole"
    database_user       = "analytics"
    database_secret_arn = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/analytics/db-password"
    kafka_bootstrap     = "10.10.10.10:9094"
    kafka_tls = {
      ca_arn          = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/kafka/ca-pem"
      certificate_arn = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/kafka/analytics/certificate-pem"
      key_arn         = "arn:aws:ssm:us-east-1:485209667102:parameter/huellamap/qa/kafka/analytics/key-pem"
    }
    cors_origins  = ["https://qa.huellamap.dynv6.net"]
    expose        = false
    desired_count = 1
  }
}
