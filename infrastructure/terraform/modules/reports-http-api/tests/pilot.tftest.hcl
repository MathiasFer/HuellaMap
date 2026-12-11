mock_provider "aws" {}

variables {
  name                  = "huellamap-qa-reports-pilot"
  environment           = "qa"
  vpc_id                = "vpc-00000000000000001"
  private_subnet_ids    = ["subnet-00000000000000001"]
  certificate_arn       = "arn:aws:acm:us-east-1:123456789012:certificate/11111111-2222-3333-4444-555555555555"
  app_security_group_id = "sg-00000000000000001"
  tags                  = {}

  config = {
    issuer             = "https://qa.example.com/auth/realms/huellamap"
    origin_server_name = "qa.example.com"
    rate_limit         = 5
    burst_limit        = 10
    log_retention_days = 7
  }
}

run "reports_routes" {
  command = plan

  assert {
    condition = (
      length(aws_apigatewayv2_route.public) == 3 &&
      length(aws_apigatewayv2_route.protected) == 6 &&
      alltrue([for route in aws_apigatewayv2_route.public : route.authorization_type == "NONE"]) &&
      alltrue([for route in aws_apigatewayv2_route.protected : route.authorization_type == "JWT" && contains(route.authorization_scopes, "profile")]) &&
      contains(keys(aws_apigatewayv2_route.protected), "GET /api/reports/mine")
    )
    error_message = "Require JWT and access scope for protected Reports routes only."
  }
}

run "verified_private_integration" {
  command = plan

  assert {
    condition = (
      aws_lb.origin.internal && aws_lb_listener.origin.protocol == "HTTPS" &&
      aws_apigatewayv2_integration.this.connection_type == "VPC_LINK" &&
      one(aws_apigatewayv2_integration.this.tls_config).server_name_to_verify == var.config.origin_server_name &&
      aws_apigatewayv2_integration.this.request_parameters["overwrite:path"] == "$request.path" &&
      aws_apigatewayv2_integration.this.timeout_milliseconds == 30000
    )
    error_message = "Keep verified TLS and preserve the original path on the private ALB integration."
  }
}

run "reject_non_qa" {
  command = plan

  variables {
    environment = "prod"
  }

  expect_failures = [aws_apigatewayv2_api.this]
}

run "reject_missing_certificate" {
  command = plan

  variables {
    certificate_arn = ""
  }

  expect_failures = [aws_apigatewayv2_api.this]
}
