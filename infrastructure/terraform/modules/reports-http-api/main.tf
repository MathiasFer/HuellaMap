locals {
  public_routes = toset([
    "GET /api/reports",
    "GET /api/reports/{reportId}",
    "GET /api/reports/{reportId}/images/{imageId}/public-url",
  ])
  protected_routes = toset([
    "GET /api/reports/mine",
    "GET /api/reports/{reportId}/images/{imageId}",
    "POST /api/reports",
    "PATCH /api/reports/{reportId}",
    "POST /api/reports/{reportId}/close",
    "POST /api/reports/analyze-image",
  ])
}

resource "aws_apigatewayv2_api" "this" {
  name          = var.name
  protocol_type = "HTTP"
  tags          = var.tags

  lifecycle {
    precondition {
      condition     = (!var.legacy_origin || var.environment == "qa") && can(regex("^arn:aws:acm:", var.certificate_arn))
      error_message = "The Reports API requires an ACM certificate for its private HTTPS ALB listener. Legacy origin mode is QA-only."
    }
  }
}

resource "aws_security_group" "link" {
  name        = "${var.name}-vpc-link"
  description = "Reports HTTP API VPC Link with HTTPS egress to QA ALB"
  vpc_id      = var.vpc_id
  tags        = var.tags
}

resource "aws_vpc_security_group_egress_rule" "alb_https" {
  security_group_id            = aws_security_group.link.id
  referenced_security_group_id = aws_security_group.origin.id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}

resource "aws_apigatewayv2_vpc_link" "this" {
  name               = var.name
  subnet_ids         = var.private_subnet_ids
  security_group_ids = [aws_security_group.link.id]
  tags               = var.tags

  depends_on = [aws_vpc_security_group_egress_rule.alb_https]
}

resource "aws_apigatewayv2_integration" "this" {
  api_id                 = aws_apigatewayv2_api.this.id
  integration_type       = "HTTP_PROXY"
  integration_method     = "ANY"
  integration_uri        = aws_lb_listener.origin.arn
  connection_type        = "VPC_LINK"
  connection_id          = aws_apigatewayv2_vpc_link.this.id
  payload_format_version = "1.0"
  timeout_milliseconds   = 30000

  tls_config {
    server_name_to_verify = var.config.origin_server_name
  }

  request_parameters = {
    "overwrite:path" = "$request.path"
  }
}

resource "aws_apigatewayv2_authorizer" "keycloak" {
  api_id           = aws_apigatewayv2_api.this.id
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]
  name             = "keycloak-reports"

  jwt_configuration {
    audience = ["reports-service"]
    issuer   = var.config.issuer
  }
}

resource "aws_apigatewayv2_route" "public" {
  for_each = local.public_routes

  api_id             = aws_apigatewayv2_api.this.id
  route_key          = each.key
  authorization_type = "NONE"
  target             = "integrations/${aws_apigatewayv2_integration.this.id}"
}

resource "aws_apigatewayv2_route" "protected" {
  for_each = local.protected_routes

  api_id               = aws_apigatewayv2_api.this.id
  route_key            = each.key
  authorization_type   = "JWT"
  authorizer_id        = aws_apigatewayv2_authorizer.keycloak.id
  authorization_scopes = ["profile"]
  target               = "integrations/${aws_apigatewayv2_integration.this.id}"
}

resource "aws_cloudwatch_log_group" "this" {
  name              = "/aws/apigateway/${var.name}"
  retention_in_days = var.config.log_retention_days
  tags              = var.tags
}

resource "aws_apigatewayv2_stage" "pilot" {
  api_id      = aws_apigatewayv2_api.this.id
  name        = "pilot"
  auto_deploy = true
  tags        = var.tags

  default_route_settings {
    throttling_rate_limit  = var.config.rate_limit
    throttling_burst_limit = var.config.burst_limit
  }

  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.this.arn
    format = jsonencode({
      requestId         = "$context.requestId"
      routeKey          = "$context.routeKey"
      status            = "$context.status"
      integrationStatus = "$context.integration.status"
      responseLength    = "$context.responseLength"
    })
  }

  depends_on = [aws_apigatewayv2_route.public, aws_apigatewayv2_route.protected]
}

output "url" {
  value = aws_apigatewayv2_stage.pilot.invoke_url
}
