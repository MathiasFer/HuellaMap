# Routes of the services of HM-68. Each route is listed: there is no path that reaches a service by accident.
variable "integration_routes" {
  description = "Services of HM-68 with public routes, and \"external-posts\" for the moderation of Reports."
  type        = set(string)
  default     = []

  validation {
    condition     = length(setsubtract(var.integration_routes, ["organization", "scraper", "enrichment", "deduplication", "external-posts"])) == 0
    error_message = "Unknown integration routes."
  }
}

locals {
  organization     = "/api/organizations"
  reports_audience = ["external-posts", "scraper"]
  integration_routes = {
    organization = [
      "POST ${local.organization}",
      "GET ${local.organization}/mine",
      "POST ${local.organization}/invitations/accept",
      "GET ${local.organization}/admin",
      "PUT ${local.organization}/admin/{id}/status",
      "GET ${local.organization}/{id}",
      "PUT ${local.organization}/{id}",
      "GET ${local.organization}/{id}/members",
      "PUT ${local.organization}/{id}/members/{accountId}",
      "DELETE ${local.organization}/{id}/members/{accountId}",
      "POST ${local.organization}/{id}/invitations",
      "GET ${local.organization}/{id}/batches",
      "PUT ${local.organization}/{id}/batches/{batchId}",
      "GET ${local.organization}/{id}/batches/{batchId}",
      "GET ${local.organization}/{id}/batches/{batchId}/rows",
      "GET ${local.organization}/{id}/exports",
      "POST ${local.organization}/{id}/exports",
      "GET ${local.organization}/{id}/exports/{exportId}",
      "GET ${local.organization}/{id}/exports/{exportId}/items",
      "GET ${local.organization}/{id}/exports/{exportId}/file",
      "GET ${local.organization}/{id}/quota",
      "PUT ${local.organization}/{id}/webhook",
      "DELETE ${local.organization}/{id}/webhook",
    ]
    enrichment = ["GET /api/enrichment/posts", "GET /api/enrichment/posts/{postId}"]
    # Administration page. It uses the token of Reports, like the moderation of the external posts.
    scraper       = ["GET /api/scraper/status", "POST /api/scraper/collections"]
    deduplication = ["GET /api/deduplication/assessments", "GET /api/deduplication/assessments/{postId}"]
    external-posts = [
      "GET /api/reports/admin/external-posts",
      "GET /api/reports/admin/external-posts/settings",
      "PUT /api/reports/admin/external-posts/settings",
      "GET /api/reports/admin/external-posts/evaluation",
      "GET /api/reports/admin/external-posts/{postId}",
      "POST /api/reports/admin/external-posts/{postId}/decisions",
    ]
  }
  integration = merge([for service in var.integration_routes : { for route in local.integration_routes[service] : route => service }]...)
}

resource "aws_apigatewayv2_authorizer" "integration" {
  for_each         = setsubtract(var.integration_routes, local.reports_audience)
  api_id           = aws_apigatewayv2_api.this.id
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]
  name             = "keycloak-${each.key}"

  jwt_configuration {
    audience = ["${each.key}-service"]
    issuer   = var.config.issuer
  }
}

# The gateway checks the token and its audience. The role and the membership are always checked by the service.
resource "aws_apigatewayv2_route" "integration" {
  for_each = local.integration

  api_id               = aws_apigatewayv2_api.this.id
  route_key            = each.key
  authorization_type   = "JWT"
  authorizer_id        = contains(local.reports_audience, each.value) ? aws_apigatewayv2_authorizer.keycloak.id : aws_apigatewayv2_authorizer.integration[each.value].id
  authorization_scopes = ["profile"]
  target               = "integrations/${aws_apigatewayv2_integration.this.id}"
}

output "origin_arn" {
  description = "Private load balancer. The services also call each other through it."
  value       = aws_lb.origin.arn
}
output "origin_dns_name" {
  value = aws_lb.origin.dns_name
}
