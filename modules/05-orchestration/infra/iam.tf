# Three roles, each with only what its part needs:
#   entry  - check the shared key, run this state machine
#   steps  - read module 12's Genesys secret, call Bedrock only with module 12's
#            guardrail, write the AI audit log and this module's table
#   states - invoke the steps function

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

data "aws_iam_policy_document" "states_trust" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["states.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

# ----------------------------------------------------------------- entry

resource "aws_iam_role" "entry" {
  name               = "${local.prefix}-triage-entry"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

data "aws_iam_policy_document" "entry" {
  #checkov:skip=CKV_AWS_356:Only X-Ray uses "*" (no resource-level permissions); no write action on "*".
  #checkov:skip=CKV_AWS_111:See CKV_AWS_356.
  statement {
    sid       = "RunTheTriageStateMachine"
    effect    = "Allow"
    actions   = ["states:StartSyncExecution"]
    resources = [aws_sfn_state_machine.triage.arn]
  }
  statement {
    # The state machine's data is encrypted with the module key, so starting an
    # execution and reading its output need the key too (through Step Functions only).
    sid       = "UseTheModuleKeyForExecutionData"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [aws_kms_key.triage.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["states.${local.region}.amazonaws.com"]
    }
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
    resources = [aws_kms_key.triage.arn]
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
    resources = ["${aws_cloudwatch_log_group.entry.arn}:*"]
  }
  statement {
    sid       = "Tracing"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"] # X-Ray doesn't support resource-level permissions for these actions.
  }
}

resource "aws_iam_role_policy" "entry" {
  name   = "triage-entry"
  role   = aws_iam_role.entry.id
  policy = data.aws_iam_policy_document.entry.json
}

# ----------------------------------------------------------------- steps

resource "aws_iam_role" "steps" {
  name               = "${local.prefix}-triage-steps"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

data "aws_iam_policy_document" "steps" {
  #checkov:skip=CKV_AWS_356:Only X-Ray uses "*" (no resource-level permissions); no write action on "*".
  #checkov:skip=CKV_AWS_111:See CKV_AWS_356.
  statement {
    sid       = "ReadTheGenesysSecret"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [local.credentials_arn]
  }
  statement {
    sid       = "DecryptTheGenesysSecretThroughSecretsManager"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [local.credentials_key_arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["secretsmanager.${local.region}.amazonaws.com"]
    }
  }
  statement {
    sid       = "InvokeModelOnlyWithThePhiGuardrail"
    effect    = "Allow"
    actions   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"] # Converse uses these
    resources = local.model_arns
    condition {
      test     = "StringEquals"
      variable = "bedrock:GuardrailIdentifier"
      values   = ["${local.guardrail_arn}:${local.guardrail_version}"]
    }
  }
  statement {
    sid       = "ApplyThePhiGuardrail"
    effect    = "Allow"
    actions   = ["bedrock:ApplyGuardrail"]
    resources = [local.guardrail_arn]
  }
  statement {
    sid       = "WriteAiActionRecords"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.ai_audit_log_group_arn}:*"]
  }
  statement {
    sid       = "WriteTriageRecords"
    effect    = "Allow"
    actions   = ["dynamodb:PutItem"]
    resources = [aws_dynamodb_table.triage.arn]
  }
  statement {
    sid       = "UseTheModuleKeyForTheTableAndEnvironment"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [aws_kms_key.triage.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["dynamodb.${local.region}.amazonaws.com", "lambda.${local.region}.amazonaws.com"]
    }
  }
  statement {
    sid       = "WriteOwnLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.steps.arn}:*"]
  }
  statement {
    sid       = "Tracing"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"] # X-Ray doesn't support resource-level permissions for these actions.
  }
}

resource "aws_iam_role_policy" "steps" {
  name   = "triage-steps"
  role   = aws_iam_role.steps.id
  policy = data.aws_iam_policy_document.steps.json
}

# ----------------------------------------------------------------- state machine

resource "aws_iam_role" "states" {
  name               = "${local.prefix}-triage-states"
  assume_role_policy = data.aws_iam_policy_document.states_trust.json
}

data "aws_iam_policy_document" "states" {
  #checkov:skip=CKV_AWS_356:Log delivery and X-Ray actions don't support resource-level permissions; no data write on "*".
  #checkov:skip=CKV_AWS_111:See CKV_AWS_356.
  statement {
    sid       = "InvokeTheStepsFunction"
    effect    = "Allow"
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.steps.arn, "${aws_lambda_function.steps.arn}:*"]
  }
  statement {
    sid       = "UseTheModuleKeyForExecutionData"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [aws_kms_key.triage.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["states.${local.region}.amazonaws.com"]
    }
  }
  statement {
    sid    = "DeliverErrorLogs"
    effect = "Allow"
    # Step Functions logging uses CloudWatch Logs delivery, which has no resource-level permissions.
    actions = ["logs:CreateLogDelivery", "logs:GetLogDelivery", "logs:UpdateLogDelivery", "logs:DeleteLogDelivery",
    "logs:ListLogDeliveries", "logs:PutResourcePolicy", "logs:DescribeResourcePolicies", "logs:DescribeLogGroups"]
    resources = ["*"]
  }
  statement {
    sid       = "Tracing"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets"]
    resources = ["*"] # X-Ray doesn't support resource-level permissions for these actions.
  }
}

resource "aws_iam_role_policy" "states" {
  name   = "triage-states"
  role   = aws_iam_role.states.id
  policy = data.aws_iam_policy_document.states.json
}
