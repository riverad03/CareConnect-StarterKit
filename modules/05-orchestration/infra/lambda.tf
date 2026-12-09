# One package (src/triage, the vendored helpers in lib/ and the contracts),
# two functions: the HTTP entry point and the state machine's steps.
locals {
  package_files = merge(
    { for f in fileset("${path.module}/../src", "triage/**/*.py") : f => file("${path.module}/../src/${f}") },
    { for f in fileset("${path.module}/../lib", "careconnect_lib/*.py") : f => file("${path.module}/../lib/${f}") },
    { for f in fileset("${path.module}/../schemas", "*.schema.json") : "schemas/${f}" => file("${path.module}/../schemas/${f}") },
    # Rules, wording and IDs (no secrets). A file, because it's over Lambda's 4 KB environment limit.
    { "triage_config.json" = local.triage_config },
  )
  entry_function_name = "${local.prefix}-triage-entry"
  steps_function_name = "${local.prefix}-triage-steps"
}

data "archive_file" "package" {
  type        = "zip"
  output_path = "${local.build}/triage.zip"

  dynamic "source" {
    for_each = local.package_files
    content {
      filename = source.key
      content  = source.value
    }
  }
}

resource "aws_cloudwatch_log_group" "entry" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; logs hold IDs and outcomes only.
  name              = "/aws/lambda/${local.entry_function_name}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.triage.arn
}

resource "aws_cloudwatch_log_group" "steps" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; logs hold IDs, levels and rule IDs, never patient text.
  name              = "/aws/lambda/${local.steps_function_name}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.triage.arn
}

resource "aws_lambda_function" "entry" {
  #checkov:skip=CKV_AWS_117:Demo-only. No VPC: the function calls AWS APIs only; a VPC would add endpoint cost.
  #checkov:skip=CKV_AWS_272:Code signing is out of scope for a demo blueprint.
  #checkov:skip=CKV_AWS_115:Reserved concurrency can fail in new accounts with low concurrency limits; left unset for a jumpstart.
  #checkov:skip=CKV_AWS_116:API Gateway invokes it synchronously for the data action; there's nothing to retry.
  function_name    = local.entry_function_name
  description      = "CareConnect step 4: run_triage data action (runs the triage state machine)"
  role             = aws_iam_role.entry.arn
  handler          = "triage.entry.handler"
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 256
  timeout          = 25 # under API Gateway's 30 s limit and the workflow's data action timeout
  filename         = data.archive_file.package.output_path
  source_code_hash = data.archive_file.package.output_base64sha256
  kms_key_arn      = aws_kms_key.triage.arn

  environment {
    variables = {
      TRIAGE_STATE_MACHINE_ARN  = aws_sfn_state_machine.triage.arn
      TRIAGE_API_KEY_SECRET_ARN = aws_secretsmanager_secret.api_key.arn
      TRIAGE_FAIL_SAFE_LEVEL    = local.highest
    }
  }

  tracing_config {
    mode = "Active"
  }

  depends_on = [aws_cloudwatch_log_group.entry, terraform_data.checks, aws_iam_role_policy.entry]
}

resource "aws_lambda_function" "steps" {
  #checkov:skip=CKV_AWS_117:Demo-only. No VPC: the function reaches the Genesys Cloud API; a VPC would add NAT cost.
  #checkov:skip=CKV_AWS_272:Code signing is out of scope for a demo blueprint.
  #checkov:skip=CKV_AWS_115:Reserved concurrency can fail in new accounts with low concurrency limits; left unset for a jumpstart.
  #checkov:skip=CKV_AWS_116:Step Functions invokes it synchronously and catches failures; there's nothing to retry asynchronously.
  function_name    = local.steps_function_name
  description      = "CareConnect step 4: triage steps (gather, decide, summarize, publish)"
  role             = aws_iam_role.steps.arn
  handler          = "triage.steps.handler"
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 256
  timeout          = 15
  filename         = data.archive_file.package.output_path
  source_code_hash = data.archive_file.package.output_base64sha256
  kms_key_arn      = aws_kms_key.triage.arn

  environment {
    variables = merge(local.governed_env, {
      TRIAGE_TABLE = aws_dynamodb_table.triage.name # the rules and wording are in triage_config.json in the package
    })
  }

  tracing_config {
    mode = "Active"
  }

  depends_on = [aws_cloudwatch_log_group.steps, terraform_data.checks, aws_iam_role_policy.steps]
}
