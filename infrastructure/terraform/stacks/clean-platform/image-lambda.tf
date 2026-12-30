# Image cleaning for uploads to incoming/ (services/scraper-service/Dockerfile.lambda). Off by default: the scraper cleans its
# own photos and does not need it. A Lambda cannot work without a role, and AWS Academy only offers LabRole, which is broader
# than the function needs. Its code only uses incoming/, raw-posts/ and image-results/.
variable "image_lambda" {
  description = "Deploys the image Lambda with this role. In AWS Academy it is LabRole."
  type = object({
    role_arn = string
  })
  default = null
}

locals {
  image_lambda      = var.image_lambda == null ? {} : { live = var.image_lambda }
  image_lambda_name = "${var.project_name}-${var.environment}-image-cleaning"
}

resource "aws_cloudwatch_log_group" "image_lambda" {
  for_each          = local.image_lambda
  name              = "/aws/lambda/${local.image_lambda_name}"
  retention_in_days = 14
  tags              = var.extra_tags
}

# Uploads that failed three times. The file itself stays in the bucket for one day.
resource "aws_sqs_queue" "image_lambda" {
  for_each                  = local.image_lambda
  name                      = "${local.image_lambda_name}-failures"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
  tags                      = var.extra_tags
}

resource "aws_lambda_function" "image" {
  for_each      = local.image_lambda
  function_name = local.image_lambda_name
  role          = each.value.role_arn
  package_type  = "Image"
  image_uri     = "${try(local.repository_urls["scraper-image-lambda"], "")}@${lookup(var.release_images, "scraper-image-lambda", "")}"
  architectures = ["x86_64"]
  memory_size   = 1024
  timeout       = 60
  tags          = var.extra_tags

  dead_letter_config {
    target_arn = aws_sqs_queue.image_lambda[each.key].arn
  }

  lifecycle {
    precondition {
      condition = (
        var.environment == "qa" && var.photo_bucket_name != null && startswith(each.value.role_arn, "arn:aws:iam::${var.expected_account_id}:role/") &&
        contains(keys(local.repository_urls), "scraper-image-lambda")
      )
      error_message = "The image Lambda is only for QA, and needs the private bucket, its registry and a role of the same account."
    }
  }
  depends_on = [aws_cloudwatch_log_group.image_lambda, terraform_data.account_guard]
}

resource "aws_lambda_permission" "image" {
  for_each       = local.image_lambda
  statement_id   = "PrivateBucket"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.image[each.key].function_name
  principal      = "s3.amazonaws.com"
  source_arn     = local.report_photos_arn
  source_account = var.expected_account_id
}

# Only incoming/: the function writes in other prefixes, so it cannot start itself.
resource "aws_s3_bucket_notification" "image" {
  for_each = local.image_lambda
  bucket   = var.photo_bucket_name

  lambda_function {
    lambda_function_arn = aws_lambda_function.image[each.key].arn
    events              = ["s3:ObjectCreated:*"]
    filter_prefix       = "incoming/"
  }
  depends_on = [aws_lambda_permission.image]
}
