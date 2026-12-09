# One package for both functions: src/agent_app, the vendored helpers in lib/ and the message schemas.

locals {
  package_files = merge(
    { for f in fileset("${path.module}/../src", "agent_app/**/*.py") : f => file("${path.module}/../src/${f}") },
    { for f in fileset("${path.module}/../lib", "careconnect_lib/*.py") : f => file("${path.module}/../lib/${f}") },
    { for f in fileset("${path.module}/../schemas", "*.schema.json") : "schemas/${f}" => file("${path.module}/../schemas/${f}") },
  )
  functions = {
    socket = { handler = "agent_app.socket_api.handler", description = "CareConnect step 5: agent app WebSocket (sign-in check, subscriptions, backlog)" }
    push   = { handler = "agent_app.push.handler", description = "CareConnect step 5: push transcript, suggestions and summary to the agent app" }
  }
}

data "archive_file" "package" {
  type        = "zip"
  output_path = "${path.module}/.build/agent_app.zip"

  dynamic "source" {
    for_each = local.package_files
    content {
      filename = source.key
      content  = source.value
    }
  }
}

resource "aws_cloudwatch_log_group" "fn" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; logs hold IDs and outcomes, never text or tokens.
  for_each          = local.functions
  name              = "/aws/lambda/${local.prefix}-${each.key}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.app.arn
}

resource "aws_lambda_function" "socket" {
  #checkov:skip=CKV_AWS_117:Demo-only. No VPC: the function reaches AWS APIs and the Genesys Cloud API; a VPC would add NAT cost.
  #checkov:skip=CKV_AWS_272:Code signing is out of scope for a demo blueprint.
  #checkov:skip=CKV_AWS_115:Reserved concurrency can fail in new accounts with low concurrency limits; left unset for a jumpstart.
  #checkov:skip=CKV_AWS_116:API Gateway invokes it synchronously; there's nothing to retry.
  function_name    = "${local.prefix}-socket"
  description      = local.functions.socket.description
  role             = aws_iam_role.fn["socket"].arn
  handler          = local.functions.socket.handler
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 256
  timeout          = 15
  filename         = data.archive_file.package.output_path
  source_code_hash = data.archive_file.package.output_base64sha256
  kms_key_arn      = aws_kms_key.app.arn

  environment {
    variables = { AGENT_APP_CONFIG = local.app_config }
  }
  tracing_config {
    mode = "Active"
  }
  depends_on = [aws_cloudwatch_log_group.fn, terraform_data.checks, aws_iam_role_policy.fn]
}

resource "aws_lambda_function" "push" {
  #checkov:skip=CKV_AWS_117:Demo-only. No VPC: the function reaches AWS APIs only; a VPC would add endpoint or NAT cost.
  #checkov:skip=CKV_AWS_272:Code signing is out of scope for a demo blueprint.
  #checkov:skip=CKV_AWS_115:Reserved concurrency can fail in new accounts with low concurrency limits; left unset for a jumpstart.
  #checkov:skip=CKV_AWS_116:EventBridge invokes it with its own retry policy and dead-letter queue (infra/eventbridge.tf).
  function_name    = "${local.prefix}-push"
  description      = local.functions.push.description
  role             = aws_iam_role.fn["push"].arn
  handler          = local.functions.push.handler
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 256
  timeout          = 15
  filename         = data.archive_file.package.output_path
  source_code_hash = data.archive_file.package.output_base64sha256
  kms_key_arn      = aws_kms_key.app.arn

  environment {
    variables = { AGENT_APP_CONFIG = local.app_config }
  }
  tracing_config {
    mode = "Active"
  }
  depends_on = [aws_cloudwatch_log_group.fn, terraform_data.checks, aws_iam_role_policy.fn]
}

# A late live update is of no use: no Lambda retries on top of EventBridge's.
resource "aws_lambda_function_event_invoke_config" "push" {
  function_name                = aws_lambda_function.push.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}
