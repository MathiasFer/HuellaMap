mock_provider "aws" {
  override_during = plan
}

run "private_subnets_have_no_public_ip_and_use_private_routes" {
  command = plan

  variables {
    environment          = "prod"
    region               = "us-east-1"
    vpc_cidr             = "10.0.0.0/16"
    availability_zones   = ["us-east-1a", "us-east-1b"]
    public_subnet_cidrs  = ["10.0.0.0/24", "10.0.1.0/24"]
    private_subnet_cidrs = ["10.0.2.0/24", "10.0.3.0/24"]
  }

  assert {
    condition     = length(aws_subnet.public) == 2 && alltrue([for subnet in aws_subnet.private : !subnet.map_public_ip_on_launch])
    error_message = "Plan must include two public subnets and keep public IP assignment off in private subnets."
  }
}

run "route_tables_link_to_the_correct_subnets" {
  command = apply

  variables {
    environment          = "prod"
    region               = "us-east-1"
    vpc_cidr             = "10.0.0.0/16"
    availability_zones   = ["us-east-1a", "us-east-1b"]
    public_subnet_cidrs  = ["10.0.0.0/24", "10.0.1.0/24"]
    private_subnet_cidrs = ["10.0.2.0/24", "10.0.3.0/24"]
  }

  assert {
    condition = alltrue([
      for association in aws_route_table_association.private :
      association.route_table_id == aws_route_table.private.id
    ]) && alltrue([for subnet in aws_subnet.private : !subnet.map_public_ip_on_launch])
    error_message = "Private subnets must use the private route table and have no public IP assignment."
  }

  assert {
    condition     = aws_route.public_default.route_table_id == aws_route_table.public.id
    error_message = "The internet default route must belong to the public route table."
  }
}
