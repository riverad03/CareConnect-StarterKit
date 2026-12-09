# One package for both functions: src/assist, the vendored helpers in lib/, the
# payload schemas, and scenario.json (prompts, sections and red flags from the
# scenario pack, written here so module code holds no story wording).

locals {
  scenario_json = jsonencode({
    suggest_system_prompt = var.suggest_system_prompt
    summary_system_prompt = var.summary_system_prompt
    summary_sections      = var.summary_sections
    red_flags             = var.red_flags
    red_flag_escalation   = var.red_flag_escalation
    kb_documents          = var.kb_documents
  })
  package_files = merge(
    { for f in fileset("${path.module}/../src", "assist/**/*.py") : f => file("${path.module}/../src/${f}") },
    { for f in fileset("${path.module}/../lib", "careconnect_lib/*.py") : f => file("${path.module}/../lib/${f}") },
    { for f in fileset("${path.module}/../schemas", "*.schema.json") : "schemas/${f}" => file("${path.module}/../schemas/${f}") },
    { "scenario.json" = local.scenario_json },
  )
  suggest_name      = "${local.prefix}-suggest"
  summarize_name    = "${local.prefix}-summarize"
  summarize_timeout = 40
}

data "archive_file" "package" {
  type        = "zip"
  output_path = "${path.module}/.build/assist.zip"

  dynamic "source" {
    for_each = local.package_files
    content {
      filename = source.key
      content  = source.value
    }
  }
}

# ----------------------------------------------------------------- suggest

resource "aws_cloudwatch_log_group" "suggest" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; logs hold IDs and outcomes, never text.
  name              = "/aws/lambda/${local.suggest_name}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.assist.arn
}

resource "aws_lambda_function" "suggest" {
  #checkov:skip=CKV_AWS_117:Demo-only. No VPC: the function reaches AWS APIs only; a VPC would add endpoint or NAT cost.
  #checkov:skip=CKV_AWS_272:Code signing is out of scope for a demo blueprint.
  #checkov:skip=CKV_AWS_115:Reserved concurrency can fail in new accounts with low concurrency limits; left unset for a jumpstart.
  #checkov:skip=CKV_AWS_116:EventBridge invokes it with its own retry policy and dead-letter queue (infra/eventbridge.tf).
  function_name    = local.suggest_name
  description      = "CareConnect step 5: grounded next-action suggestions for the nurse (governed Bedrock + knowledge base)"
  role             = aws_iam_role.suggest.arn
  handler          = "assist.suggest.handler"
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 512
  timeout          = 15
  filename         = data.archive_file.package.output_path
  source_code_hash = data.archive_file.package.output_base64sha256
  kms_key_arn      = aws_kms_key.assist.arn # also encrypts the SnapStart snapshot

  # SnapStart: a published version starts from a snapshot taken after init
  # (assist.suggest.prime_for_snapshot), so the first suggestion of a call
  # doesn't wait for the SDK to load. Each apply that changes the function
  # publishes a version; see the README's Cost section.
  publish = true
  snap_start {
    apply_on = "PublishedVersions"
  }

  environment {
    variables = merge(local.governed_env, { ASSIST_CONFIG = local.assist_config })
  }

  tracing_config {
    mode = "Active"
  }

  depends_on = [aws_cloudwatch_log_group.suggest, terraform_data.checks, aws_iam_role_policy.suggest]
}

# Live utterances invoke this alias, which points at the latest published
# (SnapStart) version. Harness requests invoke the function name ($LATEST).
resource "aws_lambda_alias" "suggest_live" {
  name             = "live"
  description      = "CareConnect: latest published suggest version (SnapStart)"
  function_name    = aws_lambda_function.suggest.function_name
  function_version = aws_lambda_function.suggest.version
}

# EventBridge already retries delivery; a failed suggestion isn't retried by
# Lambda, since a repeat would come too late to help the nurse.
resource "aws_lambda_function_event_invoke_config" "suggest" {
  function_name                = aws_lambda_function.suggest.function_name
  qualifier                    = aws_lambda_alias.suggest_live.name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}

# ----------------------------------------------------------------- summarize

resource "aws_cloudwatch_log_group" "summarize" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; logs hold IDs and outcomes, never text.
  name              = "/aws/lambda/${local.summarize_name}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.assist.arn
}

resource "aws_lambda_function" "summarize" {
  #checkov:skip=CKV_AWS_117:Demo-only. No VPC: the function reaches AWS APIs only; a VPC would add endpoint or NAT cost.
  #checkov:skip=CKV_AWS_272:Code signing is out of scope for a demo blueprint.
  #checkov:skip=CKV_AWS_115:Reserved concurrency can fail in new accounts with low concurrency limits; left unset for a jumpstart.
  #checkov:skip=CKV_AWS_116:SQS invokes it; failed messages go to the queue's dead-letter queue (infra/storage.tf).
  function_name    = local.summarize_name
  description      = "CareConnect step 5: draft call summary for the nurse to review (governed Bedrock)"
  role             = aws_iam_role.summarize.arn
  handler          = "assist.summarize.handler"
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 512
  timeout          = local.summarize_timeout
  filename         = data.archive_file.package.output_path
  source_code_hash = data.archive_file.package.output_base64sha256
  kms_key_arn      = aws_kms_key.assist.arn

  environment {
    variables = merge(local.governed_env, { ASSIST_CONFIG = local.assist_config })
  }

  tracing_config {
    mode = "Active"
  }

  depends_on = [aws_cloudwatch_log_group.summarize, terraform_data.checks, aws_iam_role_policy.summarize]
}

resource "aws_lambda_event_source_mapping" "summary_queue" {
  event_source_arn = aws_sqs_queue.summary.arn
  function_name    = aws_lambda_function.summarize.arn
  batch_size       = 1
}
