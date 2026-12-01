data "aws_caller_identity" "current" {}

data "aws_region" "current" {}

locals {
  # Must match the bucket name derived by the CI workflows:
  # huellamap-frontend-<environment>-<account_id>
  bucket_name = "${var.project_name}-frontend-${var.environment}-${data.aws_caller_identity.current.account_id}"
  bucket_arn  = "arn:aws:s3:::${local.bucket_name}"

  # The bucket itself is provisioned outside Terraform by
  # bootstrap\bootstrap-frontend.ps1: the AWS Academy SCP denies
  # s3:GetBucketObjectLockConfiguration, which the provider calls whenever it
  # reads an aws_s3_bucket resource, so no bucket resource or data source may
  # exist in this module. The bootstrap script creates the bucket with the
  # deterministic name above and enforces versioning, the public access block
  # and AES256 encryption. Only the bucket policy remains managed here because
  # aws_s3_bucket_policy never calls the Object Lock API.
}

data "aws_iam_policy_document" "bucket" {
  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [local.bucket_arn, "${local.bucket_arn}/*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }

  dynamic "statement" {
    for_each = var.deploy_principal_arn == null ? [] : [var.deploy_principal_arn]

    content {
      sid       = "FrontendDeployList"
      effect    = "Allow"
      actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
      resources = [local.bucket_arn]

      principals {
        type        = "AWS"
        identifiers = [statement.value]
      }
    }
  }

  dynamic "statement" {
    for_each = var.deploy_principal_arn == null ? [] : [var.deploy_principal_arn]

    content {
      sid    = "FrontendDeployObjects"
      effect = "Allow"
      actions = [
        "s3:GetObject",
        "s3:PutObject",
        "s3:DeleteObject",
      ]
      resources = ["${local.bucket_arn}/*"]

      principals {
        type        = "AWS"
        identifiers = [statement.value]
      }
    }
  }

  dynamic "statement" {
    for_each = var.read_principal_arns

    content {
      sid       = "FrontendReadList${statement.key}"
      effect    = "Allow"
      actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
      resources = [local.bucket_arn]

      principals {
        type        = "AWS"
        identifiers = [statement.value]
      }
    }
  }

  dynamic "statement" {
    for_each = var.read_principal_arns

    content {
      sid       = "FrontendReadObjects${statement.key}"
      effect    = "Allow"
      actions   = ["s3:GetObject"]
      resources = ["${local.bucket_arn}/*"]

      principals {
        type        = "AWS"
        identifiers = [statement.value]
      }
    }
  }
}

resource "aws_s3_bucket_policy" "this" {
  bucket = local.bucket_name
  policy = data.aws_iam_policy_document.bucket.json

  # bootstrap-frontend.ps1 enables the public access block before the first
  # apply, so PutBucketPolicy is not rejected by BlockPublicPolicy.
}
