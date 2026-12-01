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

# HM-20 Stage A: compute exists and registers with the target group, but the
# listener keeps answering the fixed HTTP 200 until Stage B verifies healthy
# targets and switches lb_default_action to "forward".
lb_default_action  = "forward"
lb_https_enabled   = true
lb_certificate_arn = "arn:aws:acm:us-east-1:485209667102:certificate/8f1639a8-7caa-4541-a536-dc5191a263f3"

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
