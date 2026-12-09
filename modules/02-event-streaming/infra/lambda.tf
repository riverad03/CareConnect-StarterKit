# Package src/followup, the vendored helpers in lib/ and the payload schemas
# into one zip. No build step and no pip: boto3 comes from the Lambda runtime.

locals {
  package_files = merge(
    { for f in fileset("${path.module}/../src", "followup/**/*.py") : f => "${path.module}/../src/${f}" },
    { for f in fileset("${path.module}/../lib", "careconnect_lib/*.py") : f => "${path.module}/../lib/${f}" },
    { for f in fileset("${path.module}/../schemas", "*.schema.json") : "schemas/${f}" => "${path.module}/../schemas/${f}" },
  )
  function_name = "${local.prefix}-followup"
}

data "archive_file" "package" {
  type        = "zip"
  output_path = "${path.module}/.build/followup.zip"

  dynamic "source" {
    for_each = local.package_files
    content {
      filename = source.key
      content  = file(source.value)
    }
  }
}

resource "aws_cloudwatch_log_group" "followup" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; logs hold no patient data.
  name              = "/aws/lambda/${local.function_name}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.followup.arn
}

resource "aws_lambda_function" "followup" {
  #checkov:skip=CKV_AWS_117:Demo-only. No VPC: the function reaches DynamoDB, EventBridge, Secrets Manager and the Genesys Cloud API; a VPC would add NAT cost.
  #checkov:skip=CKV_AWS_272:Code signing is out of scope for a demo blueprint.
  #checkov:skip=CKV_AWS_115:Reserved concurrency is the reserved_concurrency variable; unset by default because new accounts can have low concurrency limits.
  function_name                  = local.function_name
  description                    = "CareConnect step 7: care-plan workitems from Genesys Cloud wrap-up events"
  role                           = aws_iam_role.followup.arn
  handler                        = "followup.handler.handler"
  runtime                        = "python3.12"
  architectures                  = ["arm64"]
  memory_size                    = 256
  timeout                        = 30
  reserved_concurrent_executions = var.reserved_concurrency == null ? -1 : var.reserved_concurrency
  filename                       = data.archive_file.package.output_path
  source_code_hash               = data.archive_file.package.output_base64sha256
  kms_key_arn                    = aws_kms_key.followup.arn

  environment {
    variables = {
      FOLLOWUP_TABLE  = aws_dynamodb_table.followup.name
      FOLLOWUP_CONFIG = local.followup_config # IDs and scenario values only; the OAuth secret is read at runtime
    }
  }

  # Events that still fail after Lambda's async retries land here.
  dead_letter_config {
    target_arn = aws_sqs_queue.dlq.arn
  }

  tracing_config {
    mode = "Active"
  }

  depends_on = [aws_cloudwatch_log_group.followup, terraform_data.checks]
}

# EventBridge invokes the function asynchronously. Lambda retries a failed
# run twice (a retry resumes where the failed attempt stopped; see
# src/followup/store.py), then sends the event to the dead-letter queue.
resource "aws_lambda_function_event_invoke_config" "followup" {
  function_name                = aws_lambda_function.followup.function_name
  maximum_retry_attempts       = 2
  maximum_event_age_in_seconds = 3600
}
