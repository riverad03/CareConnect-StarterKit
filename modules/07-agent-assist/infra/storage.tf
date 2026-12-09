# Assist table: suggestions and summaries per call (AI-generated text), deleted
# after var.retention_hours (TTL). Module 09 reads it through this module's
# outputs (table ARN and key ARN).
resource "aws_dynamodb_table" "assist" {
  #checkov:skip=CKV_AWS_28:Demo-only. Items live 24 hours and are regenerated from the transcript; point-in-time recovery adds cost for no use.
  name         = "${local.prefix}-assist"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"

  attribute {
    name = "pk"
    type = "S"
  }
  attribute {
    name = "sk"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  server_side_encryption {
    enabled     = true
    kms_key_arn = aws_kms_key.assist.arn
  }
}

# CallEnded waits here var.summary_delay_seconds before the summary runs, so the
# call's last utterances are in module 06's table first. Messages hold IDs only.
resource "aws_sqs_queue" "summary" {
  name                       = "${local.prefix}-summary"
  delay_seconds              = var.summary_delay_seconds
  message_retention_seconds  = 3600 # a summary is of no use after an hour
  visibility_timeout_seconds = 6 * local.summarize_timeout
  kms_master_key_id          = aws_kms_key.assist.arn
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dlq.arn
    maxReceiveCount     = 3
  })
}

# Events and summary messages that couldn't be processed (IDs only), kept one day.
resource "aws_sqs_queue" "dlq" {
  name                      = "${local.prefix}-dlq"
  message_retention_seconds = 86400
  kms_master_key_id         = aws_kms_key.assist.arn
}

data "aws_iam_policy_document" "summary_queue" {
  statement {
    sid       = "CallEndedFromModule06"
    effect    = "Allow"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.summary.arn]
    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com"]
    }
    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [local.summary_rule_arn]
    }
  }
}

resource "aws_sqs_queue_policy" "summary" {
  queue_url = aws_sqs_queue.summary.id
  policy    = data.aws_iam_policy_document.summary_queue.json
}

data "aws_iam_policy_document" "dlq" {
  statement {
    sid       = "EventBridgeDeliveryFailures"
    effect    = "Allow"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.dlq.arn]
    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com"]
    }
    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [local.summary_rule_arn, local.suggest_rule_arn]
    }
  }
}

resource "aws_sqs_queue_policy" "dlq" {
  queue_url = aws_sqs_queue.dlq.id
  policy    = data.aws_iam_policy_document.dlq.json
}
