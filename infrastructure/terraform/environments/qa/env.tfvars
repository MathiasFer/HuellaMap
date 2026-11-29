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
data_ports              = [5432, 9200, 9092]
app_egress_cidr_blocks  = ["0.0.0.0/0"]

extra_tags = {
  Ticket = "HM-16"
  Sprint = "Sprint-1"
}
