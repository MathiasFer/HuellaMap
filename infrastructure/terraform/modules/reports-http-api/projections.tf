locals {
  projection_paths = {
    search = toset(["/api/search/reports"])
    analytics = toset([
      "/api/analytics/reports/dashboard",
      "/api/analytics/reports/distribution",
      "/api/analytics/reports/summary",
      "/api/analytics/reports/trend",
    ])
    map = toset(["/api/map/density", "/api/map/reports"])
  }
  projection_routes = merge({}, [
    for service in var.projection_routes : {
      for route in setproduct(["GET", "OPTIONS"], local.projection_paths[service]) :
      join(" ", route) => service == "analytics" && route[0] == "GET"
    }
  ]...)
}

resource "aws_apigatewayv2_authorizer" "analytics" {
  count            = contains(var.projection_routes, "analytics") ? 1 : 0
  api_id           = aws_apigatewayv2_api.this.id
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]
  name             = "keycloak-analytics"

  jwt_configuration {
    audience = ["analytics-service"]
    issuer   = var.config.issuer
  }
}

resource "aws_apigatewayv2_route" "projection" {
  for_each = local.projection_routes

  api_id               = aws_apigatewayv2_api.this.id
  route_key            = each.key
  authorization_type   = each.value ? "JWT" : "NONE"
  authorizer_id        = each.value ? aws_apigatewayv2_authorizer.analytics[0].id : null
  authorization_scopes = each.value ? ["profile"] : null
  target               = "integrations/${aws_apigatewayv2_integration.this.id}"
}

output "projection_paths" {
  description = "Exact paths allowed on the private listener for projection traffic."
  value       = local.projection_paths
}
