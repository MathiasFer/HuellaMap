resource "terraform_data" "clean_ecs_bootstrap" {
  lifecycle {
    precondition {
      condition = (
        (!var.lb_https_enabled || can(regex("^arn:aws:acm:${var.aws_region}:${var.expected_account_id}:certificate/", var.lb_certificate_arn))) &&
        (var.identity_ecs == null || var.lb_https_enabled) &&
        (var.reports_http_api == null || var.lb_https_enabled) &&
        (var.reports_ecs_intermediary == null || (
          var.reports_http_api != null && var.identity_ecs != null && var.postgres_rds != null &&
          var.photo_bucket_name != null && var.aws_region == "us-east-1" &&
          var.reports_http_api.issuer == "https://${var.identity_ecs.hostname}/auth/realms/huellamap"
        ))
      )
      error_message = "Use manifest digests, same-account TLS and no legacy resources. Clean Reports also needs the API, Identity, RDS and photo bucket in us-east-1."
    }
  }
}

resource "aws_ecs_cluster" "identity" {
  count = var.identity_ecs != null ? 1 : 0
  name  = "${var.project_name}-${var.environment}-identity-fargate"
  tags  = var.extra_tags

  depends_on = [terraform_data.account_guard, terraform_data.clean_ecs_bootstrap]
}
