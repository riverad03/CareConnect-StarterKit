# Transcript table: utterance text and insights for each CareConnect call,
# deleted after var.retention_hours (TTL). Modules 07 and 09 read it through
# this module's outputs (table ARN and key ARN).

resource "aws_dynamodb_table" "transcripts" {
  name         = "${local.prefix}-transcripts"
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
    kms_key_arn = aws_kms_key.transcripts.arn
  }

  point_in_time_recovery {
    enabled = true
  }
}

# Transcription events that couldn't be processed. They hold transcript text,
# so the queue is encrypted with the module's key and keeps messages one day.
resource "aws_sqs_queue" "dlq" {
  name                      = "${local.prefix}-dlq"
  message_retention_seconds = 86400
  kms_master_key_id         = aws_kms_key.transcripts.arn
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
      values   = [local.transcript_rule_arn]
    }
  }
}

resource "aws_sqs_queue_policy" "dlq" {
  queue_url = aws_sqs_queue.dlq.id
  policy    = data.aws_iam_policy_document.dlq.json
}
