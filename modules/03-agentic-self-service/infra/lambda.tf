# Package src/handoff, the vendored helpers in lib/ and the contracts into one zip.
locals {
  package_files = merge(
    { for f in fileset("${path.module}/../src", "handoff/**/*.py") : f => file("${path.module}/../src/${f}") },
    { for f in fileset("${path.module}/../lib", "careconnect_lib/*.py") : f => file("${path.module}/../lib/${f}") },
    { for f in fileset("${path.module}/../schemas", "*.schema.json") : "schemas/${f}" => file("${path.module}/../schemas/${f}") },
  )
  function_name = "${local.prefix}-handoff"
}

data "archive_file" "package" {
  type        = "zip"
  output_path = "${local.build}/handoff.zip"

  dynamic "source" {
    for_each = local.package_files
    content {
      filename = source.key
      content  = source.value
    }
  }
}

resource "aws_cloudwatch_log_group" "handoff" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; logs hold IDs and outcomes, never the handoff summary.
  name              = "/aws/lambda/${local.function_name}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.handoff.arn
}

resource "aws_lambda_function" "handoff" {
  #checkov:skip=CKV_AWS_117:Demo-only. No VPC: the function reaches the Genesys Cloud API; a VPC would add NAT cost.
  #checkov:skip=CKV_AWS_272:Code signing is out of scope for a demo blueprint.
  #checkov:skip=CKV_AWS_115:Reserved concurrency can fail in new accounts with low concurrency limits; left unset for a jumpstart.
  #checkov:skip=CKV_AWS_116:API Gateway invokes it synchronously for the data action; there's nothing to retry.
  function_name    = local.function_name
  description      = "CareConnect step 2: the AVA's handoff tool (writes the route to the conversation)"
  role             = aws_iam_role.handoff.arn
  handler          = "handoff.handler.handler"
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 256
  timeout          = 10
  filename         = data.archive_file.package.output_path
  source_code_hash = data.archive_file.package.output_base64sha256
  kms_key_arn      = aws_kms_key.handoff.arn

  environment {
    variables = {
      HANDOFF_CONFIG             = local.handoff_config # IDs and settings only; secrets are read at runtime
      HANDOFF_API_KEY_SECRET_ARN = aws_secretsmanager_secret.api_key.arn
    }
  }

  tracing_config {
    mode = "Active"
  }

  depends_on = [aws_cloudwatch_log_group.handoff, terraform_data.checks, aws_iam_role_policy.handoff]
}
