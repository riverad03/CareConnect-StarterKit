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

resource "aws_iam_role" "analyzer" {
  name               = "${local.prefix}-analyzer"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

data "aws_iam_policy_document" "analyzer" {
  #checkov:skip=CKV_AWS_356:comprehend:DetectSentiment and comprehendmedical:DetectEntitiesV2 don't support resource-level permissions, so their resource is "*".
  #checkov:skip=CKV_AWS_111:See CKV_AWS_356: no write actions are granted on "*".

  statement {
    sid       = "TranscriptTable"
    effect    = "Allow"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"]
    resources = [aws_dynamodb_table.transcripts.arn]
  }
  statement {
    sid       = "UseKeyThroughDynamoDB"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = [aws_kms_key.transcripts.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["dynamodb.${local.region}.amazonaws.com"]
    }
  }
  statement {
    sid       = "DecryptEnvironment"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.transcripts.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["lambda.${local.region}.amazonaws.com"]
    }
  }

  # Neither API supports resource-level permissions.
  statement {
    sid       = "AnalyzeText"
    effect    = "Allow"
    actions   = ["comprehend:DetectSentiment", "comprehendmedical:DetectEntitiesV2"]
    resources = ["*"]
  }

  statement {
    sid       = "PublishInsights"
    effect    = "Allow"
    actions   = ["events:PutEvents"]
    resources = [aws_cloudwatch_event_bus.insights.arn]
  }

  # Module 12's OAuth client, to read a conversation's CareConnect marker once.
  statement {
    sid       = "ReadGenesysCredentials"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [local.credentials_arn]
  }
  statement {
    sid       = "DecryptGenesysCredentials"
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
    sid       = "WriteOwnLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.analyzer.arn}:*"]
  }
  statement {
    sid       = "Tracing"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"] # X-Ray doesn't support resource-level permissions for these actions.
  }
}

resource "aws_iam_role_policy" "analyzer" {
  name   = "transcripts-analyzer"
  role   = aws_iam_role.analyzer.id
  policy = data.aws_iam_policy_document.analyzer.json
}
