# The bucket is created by scripts/clean_account.py (see clean-platform/photos.tf), and Terraform manages its protection.
locals {
  report_photos_arn = "arn:aws:s3:::${var.photo_bucket_name}"
}

resource "aws_s3_bucket_public_access_block" "report_photos" {
  count                   = 1
  bucket                  = var.photo_bucket_name
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true

  depends_on = [terraform_data.account_guard]
}

resource "aws_s3_bucket_ownership_controls" "report_photos" {
  count  = 1
  bucket = var.photo_bucket_name
  rule {
    object_ownership = "BucketOwnerEnforced"
  }

  depends_on = [terraform_data.account_guard]
}

resource "aws_s3_bucket_server_side_encryption_configuration" "report_photos" {
  count  = 1
  bucket = var.photo_bucket_name
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }

  depends_on = [terraform_data.account_guard]
}

resource "aws_s3_bucket_policy" "report_photos" {
  count  = 1
  bucket = var.photo_bucket_name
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

# The uploads for the image Lambda still have their metadata, such as the place, so they are deleted the next day.
resource "aws_s3_bucket_lifecycle_configuration" "uploads" {
  count  = contains(var.integration_repositories, "scraper-image-lambda") ? 1 : 0
  bucket = var.photo_bucket_name
  rule {
    id     = "original-uploads"
    status = "Enabled"
    filter {
      prefix = "incoming/"
    }
    expiration {
      days = 1
    }
    noncurrent_version_expiration {
      noncurrent_days = 1
    }
  }

  depends_on = [terraform_data.account_guard]
}
