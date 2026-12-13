terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
}
provider "aws" {
  profile             = "huellamap-qa"
  region              = "us-east-1"
  allowed_account_ids = ["485209667102"]
}
variable "isolated" {
  type = object({
    alb          = string
    alb_group    = string
    reports_tg   = string
    broker_group = string
    broker_ip    = string
    vpc          = string
  })
  validation {
    condition = (
      strcontains(var.isolated.alb, ":loadbalancer/app/hm36-reports-storage-pilot/") &&
      strcontains(var.isolated.reports_tg, ":targetgroup/hm36-reports-storage-pilot/") &&
      var.isolated.broker_group != "sg-0e441456acfddb284"
    )
    error_message = "Use the isolated Reports ALB and target group."
  }
}
variable "enable_jwt" {
  type    = bool
  default = false
}
resource "aws_security_group" "vpc_link" {
  name        = "hm36-isolated-gateway-vpc-link"
  description = "Only the isolated acceptance ALB"
  vpc_id      = var.isolated.vpc
}
resource "aws_vpc_security_group_egress_rule" "vpc_link" {
  security_group_id            = aws_security_group.vpc_link.id
  referenced_security_group_id = var.isolated.alb_group
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}
resource "aws_apigatewayv2_vpc_link" "pilot" {
  name               = "hm36-isolated-fargate-acceptance"
  security_group_ids = [aws_security_group.vpc_link.id]
  subnet_ids         = ["subnet-0d3142bfd218ec6fe", "subnet-08757df0e997467e8"]
}
resource "aws_vpc_security_group_ingress_rule" "gateway_tls" {
  security_group_id            = var.isolated.alb_group
  referenced_security_group_id = aws_security_group.vpc_link.id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}
resource "aws_vpc_security_group_ingress_rule" "discovery" {
  security_group_id            = var.isolated.broker_group
  referenced_security_group_id = var.isolated.alb_group
  ip_protocol                  = "tcp"
  from_port                    = 8445
  to_port                      = 8445
}
resource "aws_vpc_security_group_egress_rule" "discovery" {
  security_group_id            = var.isolated.alb_group
  referenced_security_group_id = var.isolated.broker_group
  ip_protocol                  = "tcp"
  from_port                    = 8445
  to_port                      = 8445
}
resource "aws_lb_target_group" "discovery" {
  name        = "hm36-synthetic-jwks"
  vpc_id      = var.isolated.vpc
  target_type = "ip"
  protocol    = "HTTP"
  port        = 8445
  health_check {
    path                = "/pilot/jwks"
    interval            = 15
    healthy_threshold   = 2
    unhealthy_threshold = 2
    matcher             = "200"
  }
}
resource "aws_lb_target_group_attachment" "discovery" {
  target_group_arn = aws_lb_target_group.discovery.arn
  target_id        = var.isolated.broker_ip
  port             = 8445
}
resource "aws_lb_listener" "tls" {
  load_balancer_arn = var.isolated.alb
  port              = 443
  protocol          = "HTTPS"
  certificate_arn   = "arn:aws:acm:us-east-1:485209667102:certificate/8f1639a8-7caa-4541-a536-dc5191a263f3"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  default_action {
    type             = "forward"
    target_group_arn = var.isolated.reports_tg
  }
}
resource "aws_lb_listener_rule" "discovery" {
  listener_arn = aws_lb_listener.tls.arn
  priority     = 20
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.discovery.arn
  }
  condition {
    path_pattern {
      values = ["/pilot/jwks", "/pilot/.well-known/openid-configuration"]
    }
  }
}
resource "aws_apigatewayv2_api" "pilot" {
  name          = "hm36-synthetic-fargate-acceptance"
  protocol_type = "HTTP"
}
resource "aws_apigatewayv2_integration" "pilot" {
  api_id                 = aws_apigatewayv2_api.pilot.id
  integration_uri        = aws_lb_listener.tls.arn
  integration_type       = "HTTP_PROXY"
  integration_method     = "ANY"
  connection_type        = "VPC_LINK"
  connection_id          = aws_apigatewayv2_vpc_link.pilot.id
  payload_format_version = "1.0"
  timeout_milliseconds   = 30000
  request_parameters     = { "overwrite:path" = "$request.path" }
  tls_config {
    server_name_to_verify = "qa.huellamap.dynv6.net"
  }
}
resource "aws_apigatewayv2_authorizer" "pilot" {
  count            = var.enable_jwt ? 1 : 0
  api_id           = aws_apigatewayv2_api.pilot.id
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]
  name             = "hm36-synthetic-reports-jwt"
  jwt_configuration {
    audience = ["reports-service"]
    issuer   = "${aws_apigatewayv2_api.pilot.api_endpoint}/pilot"
  }
}
resource "aws_apigatewayv2_route" "public" {
  for_each = toset([
    "GET /api/reports", "GET /api/reports/{id}",
    "GET /pilot/jwks", "GET /pilot/.well-known/openid-configuration",
  ])
  api_id             = aws_apigatewayv2_api.pilot.id
  route_key          = each.value
  authorization_type = "NONE"
  target             = "integrations/${aws_apigatewayv2_integration.pilot.id}"
}
resource "aws_apigatewayv2_route" "protected" {
  for_each             = var.enable_jwt ? toset(["GET /api/reports/mine", "PATCH /api/reports/{id}"]) : toset([])
  api_id               = aws_apigatewayv2_api.pilot.id
  route_key            = each.value
  authorization_type   = "JWT"
  authorizer_id        = aws_apigatewayv2_authorizer.pilot[0].id
  authorization_scopes = ["reports:read"]
  target               = "integrations/${aws_apigatewayv2_integration.pilot.id}"
}
resource "aws_apigatewayv2_stage" "pilot" {
  api_id      = aws_apigatewayv2_api.pilot.id
  name        = "$default"
  auto_deploy = true
  default_route_settings {
    throttling_rate_limit  = 20
    throttling_burst_limit = 30
  }
}
output "url" {
  value = aws_apigatewayv2_api.pilot.api_endpoint
}
