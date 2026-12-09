# One role per function, plus the role EventBridge Scheduler uses to invoke the sender.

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

locals {
  kms_via = {
    dynamodb = "dynamodb.${local.region}.amazonaws.com"
    lambda   = "lambda.${local.region}.amazonaws.com"
    sqs      = "sqs.${local.region}.amazonaws.com"
    sm       = "secretsmanager.${local.region}.amazonaws.com"
  }
  sender_function_arn = "arn:${local.partition}:lambda:${local.region}:${local.account_id}:function:${local.prefix}-sender"
  schedule_arns       = "arn:${local.partition}:scheduler:${local.region}:${local.account_id}:schedule/${aws_scheduler_schedule_group.reminders.name}/*"
}

# ----------------------------------------------------------------- statements shared by the functions

data "aws_iam_policy_document" "common" {
  statement {
    sid       = "UseKeyThroughDynamoDB"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = [aws_kms_key.reminders.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = [local.kms_via.dynamodb]
    }
  }
  statement {
    sid       = "DecryptEnvironment"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.reminders.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = [local.kms_via.lambda]
    }
  }
  statement {
    sid       = "Tracing"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"] # X-Ray doesn't support resource-level permissions for these actions.
  }
}

# Module 12's OAuth client secret for the Genesys Cloud Platform API.
data "aws_iam_policy_document" "genesys_credentials" {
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
      values   = [local.kms_via.sm]
    }
  }
}

# ----------------------------------------------------------------- planner

resource "aws_iam_role" "planner" {
  name               = "${local.prefix}-planner"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

data "aws_iam_policy_document" "planner" {
  source_policy_documents = [data.aws_iam_policy_document.common.json, data.aws_iam_policy_document.genesys_credentials.json]

  statement {
    sid       = "PlanRecords"
    effect    = "Allow"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem"]
    resources = [aws_dynamodb_table.reminders.arn]
    condition {
      test     = "ForAllValues:StringLike"
      variable = "dynamodb:LeadingKeys"
      values   = ["PLAN#*"]
    }
  }

  # Module 08's follow-up function: create_followup_grant (and nothing else in module 08).
  statement {
    sid       = "AskModule08ForAGrant"
    effect    = "Allow"
    actions   = ["lambda:InvokeFunction"]
    resources = [local.followup_function_arn]
  }

  statement {
    sid       = "CreateReminderSchedules"
    effect    = "Allow"
    actions   = ["scheduler:CreateSchedule"]
    resources = [local.schedule_arns]
  }
  statement {
    sid       = "PassTheSchedulerRole"
    effect    = "Allow"
    actions   = ["iam:PassRole"]
    resources = [aws_iam_role.scheduler.arn]
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["scheduler.amazonaws.com"]
    }
  }
  # Scheduler encrypts the payload with this key using the caller's permissions.
  statement {
    sid       = "EncryptSchedulePayloads"
    effect    = "Allow"
    actions   = ["kms:DescribeKey", "kms:GenerateDataKey", "kms:Decrypt"]
    resources = [aws_kms_key.reminders.arn]
  }

  statement {
    sid       = "WriteOwnLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.fn["planner"].arn}:*"]
  }
  statement {
    sid       = "DeadLetterOnFailure"
    effect    = "Allow"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.dlq.arn]
  }
  statement {
    sid       = "EncryptDeadLetters"
    effect    = "Allow"
    actions   = ["kms:GenerateDataKey", "kms:Decrypt"]
    resources = [aws_kms_key.reminders.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = [local.kms_via.sqs]
    }
  }
}

resource "aws_iam_role_policy" "planner" {
  name   = "reminders-planner"
  role   = aws_iam_role.planner.id
  policy = data.aws_iam_policy_document.planner.json
}

# ----------------------------------------------------------------- sender

resource "aws_iam_role" "sender" {
  name               = "${local.prefix}-sender"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

data "aws_iam_policy_document" "sender" {
  source_policy_documents = [data.aws_iam_policy_document.common.json, data.aws_iam_policy_document.genesys_credentials.json]

  statement {
    sid       = "SendClaims"
    effect    = "Allow"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"]
    resources = [aws_dynamodb_table.reminders.arn]
    condition {
      test     = "ForAllValues:StringLike"
      variable = "dynamodb:LeadingKeys"
      values   = ["SEND#*", "PLAN#*"]
    }
  }

  # Module 08's follow-up function: get_followup_contact.
  statement {
    sid       = "AskModule08ForTheContact"
    effect    = "Allow"
    actions   = ["lambda:InvokeFunction"]
    resources = [local.followup_function_arn]
  }

  # Voice only: the sender schedules the contact cleanup after the call.
  dynamic "statement" {
    for_each = local.use_voice ? [1] : []
    content {
      sid       = "ScheduleContactCleanup"
      effect    = "Allow"
      actions   = ["scheduler:CreateSchedule"]
      resources = [local.schedule_arns]
    }
  }
  dynamic "statement" {
    for_each = local.use_voice ? [1] : []
    content {
      sid       = "PassTheSchedulerRole"
      effect    = "Allow"
      actions   = ["iam:PassRole"]
      resources = [aws_iam_role.scheduler.arn]
      condition {
        test     = "StringEquals"
        variable = "iam:PassedToService"
        values   = ["scheduler.amazonaws.com"]
      }
    }
  }
  dynamic "statement" {
    for_each = local.use_voice ? [1] : []
    content {
      sid       = "EncryptSchedulePayloads"
      effect    = "Allow"
      actions   = ["kms:DescribeKey", "kms:GenerateDataKey", "kms:Decrypt"]
      resources = [aws_kms_key.reminders.arn]
    }
  }

  statement {
    sid       = "WriteOwnLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.fn["sender"].arn}:*"]
  }
}

resource "aws_iam_role_policy" "sender" {
  name   = "reminders-sender"
  role   = aws_iam_role.sender.id
  policy = data.aws_iam_policy_document.sender.json
}

# ----------------------------------------------------------------- inbox (open messaging only)

resource "aws_iam_role" "inbox" {
  count              = local.use_open_messaging ? 1 : 0
  name               = "${local.prefix}-inbox"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

data "aws_iam_policy_document" "inbox" {
  count                   = local.use_open_messaging ? 1 : 0
  source_policy_documents = [data.aws_iam_policy_document.common.json]

  statement {
    sid       = "InboxMessages"
    effect    = "Allow"
    actions   = ["dynamodb:PutItem", "dynamodb:Query"]
    resources = [aws_dynamodb_table.reminders.arn]
    condition {
      test     = "ForAllValues:StringLike"
      variable = "dynamodb:LeadingKeys"
      values   = ["INBOX#*"]
    }
  }
  statement {
    sid       = "ReadInboxSecrets"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.webhook_signature[0].arn, aws_secretsmanager_secret.inbox_key[0].arn]
  }
  statement {
    sid       = "DecryptInboxSecrets"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.reminders.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = [local.kms_via.sm]
    }
  }
  statement {
    sid       = "WriteOwnLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.fn["inbox"].arn}:*"]
  }
}

resource "aws_iam_role_policy" "inbox" {
  count  = local.use_open_messaging ? 1 : 0
  name   = "reminders-inbox"
  role   = aws_iam_role.inbox[0].id
  policy = data.aws_iam_policy_document.inbox[0].json
}

# ----------------------------------------------------------------- EventBridge Scheduler execution role

data "aws_iam_policy_document" "scheduler_trust" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
    # Scheduler presents the schedule *group* ARN here, not the schedule's own ARN.
    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [aws_scheduler_schedule_group.reminders.arn]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  name               = "${local.prefix}-scheduler"
  assume_role_policy = data.aws_iam_policy_document.scheduler_trust.json
}

data "aws_iam_policy_document" "scheduler" {
  statement {
    sid       = "InvokeTheSender"
    effect    = "Allow"
    actions   = ["lambda:InvokeFunction"]
    resources = [local.sender_function_arn]
  }
  statement {
    sid       = "DecryptSchedulePayloads"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.reminders.arn]
  }
  statement {
    sid       = "DeadLetterUndeliveredReminders"
    effect    = "Allow"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.dlq.arn]
  }
  statement {
    sid       = "EncryptDeadLetters"
    effect    = "Allow"
    actions   = ["kms:GenerateDataKey"]
    resources = [aws_kms_key.reminders.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = [local.kms_via.sqs]
    }
  }
}

resource "aws_iam_role_policy" "scheduler" {
  name   = "reminders-scheduler"
  role   = aws_iam_role.scheduler.id
  policy = data.aws_iam_policy_document.scheduler.json
}
