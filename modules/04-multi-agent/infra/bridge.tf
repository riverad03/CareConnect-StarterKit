# ----------------------------------------------------------------- the bridge (A2A client)
#
# The AVA's check_prior_authorization data action -> API Gateway -> this
# function -> module 08 (coverage) -> the agent (A2A over SigV4).

locals {
  bridge_function_name = "${local.prefix}-pa-bridge"
  bridge_files = merge(
    { for f in fileset("${path.module}/../src", "bridge/**/*.py") : f => file("${path.module}/../src/${f}") },
    # The version 2 route imports the investigation package and the policy rules lazily. Added only when the investigation is on, so
    # with it off the package is exactly the version 1 package.
    local.inv ? { for f in setunion([for g in local.bridge_investigation_globs : fileset("${path.module}/../src", g)]...) : f => file("${path.module}/../src/${f}") } : {},
    { for f in fileset("${path.module}/../lib", "careconnect_lib/*.py") : f => file("${path.module}/../lib/${f}") },
    { for f in fileset("${path.module}/../schemas", "*.schema.json") : "schemas/${f}" => file("${path.module}/../schemas/${f}") },
  )
  bridge_config = jsonencode({
    procedure_ids  = [for p in var.procedures : p.id]
    case_offer_for = var.case.offer_for
  })
}

data "archive_file" "bridge" {
  type        = "zip"
  output_path = "${local.build}/bridge.zip"

  dynamic "source" {
    for_each = local.bridge_files
    content {
      filename = source.key
      content  = source.value
    }
  }
}

data "aws_iam_policy_document" "lambda_trust" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "bridge" {
  name               = "${local.prefix}-pa-bridge"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

data "aws_iam_policy_document" "bridge" {
  #checkov:skip=CKV_AWS_356:Only X-Ray uses "*" (no resource-level permissions); no write action on "*".
  #checkov:skip=CKV_AWS_111:See CKV_AWS_356.
  statement {
    sid       = "CallThisAgentOnly"
    effect    = "Allow"
    actions   = ["bedrock-agentcore:InvokeAgentRuntime"]
    resources = [aws_bedrockagentcore_agent_runtime.agent.agent_runtime_arn, "${aws_bedrockagentcore_agent_runtime.agent.agent_runtime_arn}/runtime-endpoint/DEFAULT"]
  }

  statement {
    sid       = "ReadCoverageFromModule08"
    effect    = "Allow"
    actions   = ["lambda:InvokeFunction"]
    resources = [local.ehr_read_function_arn]
  }

  statement {
    sid       = "RecordChecksInModule08"
    effect    = "Allow"
    actions   = ["lambda:InvokeFunction"]
    resources = [local.ehr_write_function_arn]
  }

  statement {
    sid       = "ReadTheSharedKey"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.api_key.arn]
  }

  statement {
    sid       = "DecryptThroughSecretsManagerAndLambda"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.agent.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["secretsmanager.${local.region}.amazonaws.com", "lambda.${local.region}.amazonaws.com"]
    }
  }

  statement {
    sid       = "WriteOwnLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.bridge.arn}:*"]
  }

  statement {
    sid       = "Tracing"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"] # X-Ray doesn't support resource-level permissions for these actions.
  }
}

resource "aws_iam_role_policy" "bridge" {
  name   = "pa-bridge"
  role   = aws_iam_role.bridge.id
  policy = data.aws_iam_policy_document.bridge.json
}

resource "aws_cloudwatch_log_group" "bridge" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; logs hold IDs, field names and outcomes.
  name              = "/aws/lambda/${local.bridge_function_name}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.agent.arn
}

resource "aws_lambda_function" "bridge" {
  #checkov:skip=CKV_AWS_117:Demo-only. No VPC: the function calls AWS APIs only; a VPC would add endpoint cost.
  #checkov:skip=CKV_AWS_272:Code signing is out of scope for a demo blueprint.
  #checkov:skip=CKV_AWS_115:Reserved concurrency can fail in new accounts with low concurrency limits; left unset for a jumpstart.
  #checkov:skip=CKV_AWS_116:API Gateway invokes it synchronously for the data action; there's nothing to retry.
  function_name    = local.bridge_function_name
  description      = "CareConnect step 3: check_prior_authorization (A2A client for the prior authorization agent)"
  role             = aws_iam_role.bridge.arn
  handler          = "bridge.handler.handler"
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 1769 # a Lambda's CPU follows its memory: at 256 MB the first call after idle took about 5 s, mostly imports and client setup (measured December 2026)
  timeout          = 20 # the A2A call times out at 15 s; Genesys Cloud data actions allow about 20 s
  filename         = data.archive_file.bridge.output_path
  source_code_hash = data.archive_file.bridge.output_base64sha256
  kms_key_arn      = aws_kms_key.agent.arn

  environment {
    variables = merge({
      AGENT_RUNTIME_ARN         = aws_bedrockagentcore_agent_runtime.agent.agent_runtime_arn
      EHR_READ_FUNCTION         = local.ehr_read_function_name
      EHR_WRITE_FUNCTION        = local.ehr_write_function_name
      BRIDGE_API_KEY_SECRET_ARN = aws_secretsmanager_secret.api_key.arn
      BRIDGE_CONFIG             = local.bridge_config
      CARECONNECT_DEPLOYMENT    = var.deployment_name
      RED_TEAM_ENABLED          = tostring(var.ai_red_team_entry_points)
    }, local.inv ? merge(local.investigation_env, { INVESTIGATION_ENABLED = tostring(var.investigation_admit_new_requests) }) : {})
  }

  tracing_config {
    mode = "Active"
  }

  depends_on = [aws_cloudwatch_log_group.bridge, terraform_data.checks, aws_iam_role_policy.bridge, aws_iam_role_policy.bridge_investigation]
}
