# ----------------------------------------------------------------- table
#
# PLAN#  one follow-up grant ID per wrap-up (reused on duplicate events)
# SEND#  one claim per reminder (sent at most once)
# INBOX# open messaging demo inbox, text kept 24 hours
# Every item expires (TTL on expires_at).

resource "aws_dynamodb_table" "reminders" {
  name         = "${local.prefix}-reminders"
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
    kms_key_arn = aws_kms_key.reminders.arn
  }

  point_in_time_recovery {
    enabled = true
  }
}

# ----------------------------------------------------------------- dead-letter queue
#
# FollowUpPlanned events the planner couldn't process (after EventBridge and
# Lambda retries) and schedules that couldn't invoke the sender. Messages hold
# IDs and times only. See the README for how to inspect and redrive them.

resource "aws_sqs_queue" "dlq" {
  name                      = "${local.prefix}-dlq"
  message_retention_seconds = 1209600 # 14 days
  kms_master_key_id         = aws_kms_key.reminders.arn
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
      values   = [local.plan_rule_arn]
    }
  }
}

resource "aws_sqs_queue_policy" "dlq" {
  queue_url = aws_sqs_queue.dlq.id
  policy    = data.aws_iam_policy_document.dlq.json
}

# ----------------------------------------------------------------- schedule group
#
# Every reminder is a one-time schedule in this group. Deleting the group at
# teardown deletes any reminders that haven't gone out yet.

resource "aws_scheduler_schedule_group" "reminders" {
  name = "careconnect-${var.deployment_name}-10"
}
