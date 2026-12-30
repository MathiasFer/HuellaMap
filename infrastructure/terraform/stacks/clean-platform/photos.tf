variable "photo_bucket_name" {
  description = "Unique photo bucket name for a clean deployment. Access remains private."
  type        = string
  default     = null
}

# AWS Academy denies reading the Object Lock settings, which Terraform does for every aws_s3_bucket. The bucket is
# created by scripts/clean_account.py, and Terraform manages its protection.
locals {
  report_photos     = var.photo_bucket_name == null || var.persistent != null ? [] : [var.photo_bucket_name]
  report_photos_arn = "arn:aws:s3:::${coalesce(var.photo_bucket_name, "disabled")}"
}

resource "aws_s3_bucket_public_access_block" "report_photos" {
  count                   = length(local.report_photos)
  bucket                  = local.report_photos[count.index]
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true

  depends_on = [terraform_data.account_guard, terraform_data.clean_ecs_bootstrap]
}

resource "aws_s3_bucket_ownership_controls" "report_photos" {
  count  = length(local.report_photos)
  bucket = local.report_photos[count.index]
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "report_photos" {
  count  = length(local.report_photos)
  bucket = local.report_photos[count.index]
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_policy" "report_photos" {
  count  = length(local.report_photos)
  bucket = local.report_photos[count.index]
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "DenyPlaintext"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [local.report_photos_arn, "${local.report_photos_arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
  depends_on = [aws_s3_bucket_public_access_block.report_photos]
}

output "photo_bucket_name" {
  value = var.photo_bucket_name
}
