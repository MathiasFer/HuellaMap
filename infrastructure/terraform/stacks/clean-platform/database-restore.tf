# Temporary storage for a database restore or backup. scripts/clean_account.py creates the bucket, enables this
# protection, and removes both when it ends. See photos.tf for why the bucket is not a Terraform resource.
variable "database_restore_storage" {
  description = "Protects the temporary bucket of a database restore or backup."
  type        = bool
  default     = false
}

locals {
  restore_bucket     = "${var.project_name}-restore-${var.environment}-${var.expected_account_id}"
  restore_buckets    = var.database_restore_storage ? [local.restore_bucket] : []
  restore_bucket_arn = "arn:aws:s3:::${local.restore_bucket}"
}

resource "terraform_data" "database_restore" {
  count = length(local.restore_buckets)

  lifecycle {
    precondition {
      condition     = var.database_bootstrap != null
      error_message = "The restore storage is only used by the database tasks."
    }
  }

  depends_on = [terraform_data.account_guard]
}

resource "aws_s3_bucket_public_access_block" "database_restore" {
  count                   = length(local.restore_buckets)
  bucket                  = local.restore_buckets[count.index]
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true

  depends_on = [terraform_data.database_restore]
}

resource "aws_s3_bucket_ownership_controls" "database_restore" {
  count  = length(local.restore_buckets)
  bucket = local.restore_buckets[count.index]
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "database_restore" {
  count  = length(local.restore_buckets)
  bucket = local.restore_buckets[count.index]
  rule {
    bucket_key_enabled = true
    apply_server_side_encryption_by_default {
      sse_algorithm = "aws:kms"
    }
  }
}

# Safety net if the operator's computer stops before the verified cleanup.
resource "aws_s3_bucket_lifecycle_configuration" "database_restore" {
  count  = length(local.restore_buckets)
  bucket = local.restore_buckets[count.index]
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
  count  = length(local.restore_buckets)
  bucket = local.restore_buckets[count.index]
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyPlaintext"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource  = [local.restore_bucket_arn, "${local.restore_bucket_arn}/*"]
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
      {
        # In AWS Academy every host shares LabRole, so a plain read with its credentials is refused.
        Sid       = "ReadOnlyThroughPresignedAddress"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:GetObject"
        Resource  = "${local.restore_bucket_arn}/*"
        Condition = { StringNotEquals = { "s3:authType" = "REST-QUERY-STRING" } }
      },
      {
        Sid       = "ReadOnlyForFifteenMinutes"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:GetObject"
        Resource  = "${local.restore_bucket_arn}/*"
        Condition = { NumericGreaterThan = { "s3:signatureAge" = "900000" } }
      },
    ]
  })
  depends_on = [aws_s3_bucket_public_access_block.database_restore]
}
