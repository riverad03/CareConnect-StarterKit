# Package src/transcripts, the vendored helpers in lib/ and the payload schemas into one zip.

locals {
  package_files = merge(
    { for f in fileset("${path.module}/../src", "transcripts/**/*.py") : f => "${path.module}/../src/${f}" },
    { for f in fileset("${path.module}/../lib", "careconnect_lib/*.py") : f => "${path.module}/../lib/${f}" },
    { for f in fileset("${path.module}/../schemas", "*.schema.json") : "schemas/${f}" => "${path.module}/../schemas/${f}" },
  )
  function_name = "${local.prefix}-analyzer"
}

data "archive_file" "package" {
  type        = "zip"
  output_path = "${path.module}/.build/transcripts.zip"

  dynamic "source" {
    for_each = local.package_files
    content {
      filename = source.key
      content  = file(source.value)
    }
  }
}

resource "aws_cloudwatch_log_group" "analyzer" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; logs hold IDs and scores, never transcript text.
  name              = "/aws/lambda/${local.function_name}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.transcripts.arn
}

resource "aws_lambda_function" "analyzer" {
  #checkov:skip=CKV_AWS_117:Demo-only. No VPC: the function reaches AWS APIs and the Genesys Cloud API; a VPC would add NAT cost.
  #checkov:skip=CKV_AWS_272:Code signing is out of scope for a demo blueprint.
  #checkov:skip=CKV_AWS_115:Reserved concurrency can fail in new accounts with low concurrency limits; left unset for a jumpstart.
  #checkov:skip=CKV_AWS_116:EventBridge invokes it with its own retry policy and dead-letter queue (infra/eventbridge.tf).
  function_name    = local.function_name
  description      = "CareConnect step 5: sentiment and clinical entities for live call transcripts"
  role             = aws_iam_role.analyzer.arn
  handler          = "transcripts.handler.handler"
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 512 # more CPU for the two parallel Comprehend calls
  timeout          = 15
  filename         = data.archive_file.package.output_path
  source_code_hash = data.archive_file.package.output_base64sha256
  kms_key_arn      = aws_kms_key.transcripts.arn

  environment {
    variables = {
      TRANSCRIPTS_TABLE  = aws_dynamodb_table.transcripts.name
      TRANSCRIPTS_CONFIG = local.transcripts_config # IDs and settings only; the OAuth secret is read at runtime
    }
  }

  tracing_config {
    mode = "Active"
  }

  depends_on = [aws_cloudwatch_log_group.analyzer, terraform_data.checks]
}
