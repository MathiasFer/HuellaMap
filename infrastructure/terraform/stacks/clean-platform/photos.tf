variable "photo_bucket_name" {
  description = "Unique photo bucket name for a clean deployment. Access remains private."
  type        = string
  default     = null
}

resource "aws_s3_bucket" "report_photos" {
  count  = var.photo_bucket_name != null ? 1 : 0
  bucket = var.photo_bucket_name
  tags   = var.extra_tags

  depends_on = [terraform_data.account_guard, terraform_data.clean_ecs_bootstrap]
}

resource "aws_s3_bucket_public_access_block" "report_photos" {
  count                   = length(aws_s3_bucket.report_photos)
  bucket                  = aws_s3_bucket.report_photos[count.index].id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "report_photos" {
  count  = length(aws_s3_bucket.report_photos)
  bucket = aws_s3_bucket.report_photos[count.index].id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "report_photos" {
  count  = length(aws_s3_bucket.report_photos)
  bucket = aws_s3_bucket.report_photos[count.index].id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_policy" "report_photos" {
  count  = length(aws_s3_bucket.report_photos)
  bucket = aws_s3_bucket.report_photos[count.index].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "DenyPlaintext"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.report_photos[count.index].arn, "${aws_s3_bucket.report_photos[count.index].arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
  depends_on = [aws_s3_bucket_public_access_block.report_photos]
}

output "photo_bucket_name" {
  value = one(aws_s3_bucket.report_photos[*].bucket)
}
