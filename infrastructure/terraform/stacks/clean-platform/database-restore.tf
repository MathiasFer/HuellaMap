# Temporary storage for a database restore. Enable it before the restore and disable it afterwards: the bucket
# is then deleted, which AWS only allows when it is empty.
variable "database_restore_storage" {
  description = "Creates the temporary encrypted bucket used by scripts/run-database-bootstrap.py --restore."
  type        = bool
  default     = false
}

resource "aws_s3_bucket" "database_restore" {
  count         = var.database_restore_storage ? 1 : 0
  bucket        = "${var.project_name}-restore-${var.environment}-${var.expected_account_id}"
  force_destroy = false
  tags          = var.extra_tags

  depends_on = [terraform_data.account_guard]

  lifecycle {
    precondition {
      condition     = var.database_bootstrap != null
      error_message = "The restore storage is only used by the database bootstrap task."
    }
  }
}

resource "aws_s3_bucket_public_access_block" "database_restore" {
  count                   = length(aws_s3_bucket.database_restore)
  bucket                  = aws_s3_bucket.database_restore[count.index].id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "database_restore" {
  count  = length(aws_s3_bucket.database_restore)
  bucket = aws_s3_bucket.database_restore[count.index].id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "database_restore" {
  count  = length(aws_s3_bucket.database_restore)
  bucket = aws_s3_bucket.database_restore[count.index].id
  rule {
    bucket_key_enabled = true
    apply_server_side_encryption_by_default {
      sse_algorithm = "aws:kms"
    }
  }
}

# Safety net if the operator's computer stops before the verified cleanup.
resource "aws_s3_bucket_lifecycle_configuration" "database_restore" {
  count  = length(aws_s3_bucket.database_restore)
  bucket = aws_s3_bucket.database_restore[count.index].id
  rule {
    id     = "expire"
    status = "Enabled"
    filter {}
    expiration {
      days = 1
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

resource "aws_s3_bucket_policy" "database_restore" {
  count  = length(aws_s3_bucket.database_restore)
  bucket = aws_s3_bucket.database_restore[count.index].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyPlaintext"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource  = [aws_s3_bucket.database_restore[count.index].arn, "${aws_s3_bucket.database_restore[count.index].arn}/*"]
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
      {
        # In AWS Academy every host shares LabRole, so a plain read with its credentials is refused.
        Sid       = "ReadOnlyThroughPresignedAddress"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:GetObject"
        Resource  = "${aws_s3_bucket.database_restore[count.index].arn}/*"
        Condition = { StringNotEquals = { "s3:authType" = "REST-QUERY-STRING" } }
      },
      {
        Sid       = "ReadOnlyForFifteenMinutes"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:GetObject"
        Resource  = "${aws_s3_bucket.database_restore[count.index].arn}/*"
        Condition = { NumericGreaterThan = { "s3:signatureAge" = "900000" } }
      },
    ]
  })
  depends_on = [aws_s3_bucket_public_access_block.database_restore]
}
