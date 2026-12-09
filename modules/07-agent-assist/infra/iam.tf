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

# ----------------------------------------------------------------- shared statements

data "aws_iam_policy_document" "common" {
  # Read module 06's transcript (declared dependency): query only, and decrypt
  # its key only through DynamoDB.
  statement {
    sid       = "ReadTranscripts"
    effect    = "Allow"
    actions   = ["dynamodb:Query"]
    resources = [local.transcript_table_arn]
  }
  statement {
    sid       = "DecryptTranscriptsThroughDynamoDB"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:DescribeKey"]
    resources = [local.transcript_kms_key_arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["dynamodb.${local.region}.amazonaws.com"]
    }
  }
  statement {
    sid       = "UseOwnKeyThroughDynamoDBAndSqs"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = [aws_kms_key.assist.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["dynamodb.${local.region}.amazonaws.com", "sqs.${local.region}.amazonaws.com"]
    }
  }
  statement {
    sid       = "DecryptEnvironment"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.assist.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["lambda.${local.region}.amazonaws.com"]
    }
  }

  # Governed AI (modules/README.md section 10): models only with module 12's guardrail.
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
    sid       = "PublishAssistEvents"
    effect    = "Allow"
    actions   = ["events:PutEvents"]
    resources = [aws_cloudwatch_event_bus.assist.arn]
  }
  statement {
    sid       = "Tracing"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"] # X-Ray doesn't support resource-level permissions for these actions.
  }
}

# ----------------------------------------------------------------- suggest

resource "aws_iam_role" "suggest" {
  name               = "${local.prefix}-suggest"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

data "aws_iam_policy_document" "suggest" {
  #checkov:skip=CKV_AWS_356:Only X-Ray uses "*" (no resource-level permissions); no write action on "*".
  #checkov:skip=CKV_AWS_111:See CKV_AWS_356.
  source_policy_documents = [data.aws_iam_policy_document.common.json]

  statement {
    sid       = "AssistTable"
    effect    = "Allow"
    actions   = ["dynamodb:PutItem", "dynamodb:UpdateItem"]
    resources = [aws_dynamodb_table.assist.arn]
  }
  statement {
    sid       = "RetrieveProcedures"
    effect    = "Allow"
    actions   = ["bedrock:Retrieve"]
    resources = [aws_bedrockagent_knowledge_base.procedures.arn]
  }
  statement {
    sid       = "WriteOwnLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.suggest.arn}:*"]
  }
}

resource "aws_iam_role_policy" "suggest" {
  name   = "assist-suggest"
  role   = aws_iam_role.suggest.id
  policy = data.aws_iam_policy_document.suggest.json
}

# ----------------------------------------------------------------- summarize

resource "aws_iam_role" "summarize" {
  name               = "${local.prefix}-summarize"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

data "aws_iam_policy_document" "summarize" {
  #checkov:skip=CKV_AWS_356:Only X-Ray uses "*" (no resource-level permissions); no write action on "*".
  #checkov:skip=CKV_AWS_111:See CKV_AWS_356.
  source_policy_documents = [data.aws_iam_policy_document.common.json]

  statement {
    sid       = "AssistTable"
    effect    = "Allow"
    actions   = ["dynamodb:PutItem", "dynamodb:DeleteItem"]
    resources = [aws_dynamodb_table.assist.arn]
  }
  statement {
    sid       = "SummaryQueue"
    effect    = "Allow"
    actions   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:ChangeMessageVisibility"]
    resources = [aws_sqs_queue.summary.arn]
  }
  statement {
    sid       = "WriteOwnLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.summarize.arn}:*"]
  }
}

resource "aws_iam_role_policy" "summarize" {
  name   = "assist-summarize"
  role   = aws_iam_role.summarize.id
  policy = data.aws_iam_policy_document.summarize.json
}
