# Customer-managed key for this module's stored data: the table (grant IDs,
# send claims, inbox messages), the dead-letter queues, the schedule payloads,
# the Lambda environment, the secrets and the functions' logs.

data "aws_iam_policy_document" "kms" {
  #checkov:skip=CKV_AWS_111:Key policy. Resource "*" in a key policy means this key only.
  #checkov:skip=CKV_AWS_356:Key policy. Resource "*" in a key policy means this key only.
  #checkov:skip=CKV_AWS_109:Key policy. Account-root administration is the AWS-recommended default; IAM still decides who.

  statement {
    sid       = "AccountAdministersKey"
    effect    = "Allow"
    resources = ["*"] # In a key policy, "*" means this key.
    actions = [
      "kms:CancelKeyDeletion", "kms:CreateAlias", "kms:CreateGrant", "kms:Decrypt", "kms:DeleteAlias",
      "kms:DescribeKey", "kms:DisableKey", "kms:DisableKeyRotation", "kms:EnableKey", "kms:EnableKeyRotation",
      "kms:Encrypt", "kms:GenerateDataKey", "kms:GenerateDataKeyWithoutPlaintext", "kms:GetKeyPolicy",
      "kms:GetKeyRotationStatus", "kms:ListAliases", "kms:ListGrants", "kms:ListKeyPolicies",
      "kms:ListResourceTags", "kms:PutKeyPolicy", "kms:ReEncryptFrom", "kms:ReEncryptTo", "kms:RetireGrant",
      "kms:RevokeGrant", "kms:RotateKeyOnDemand", "kms:ScheduleKeyDeletion", "kms:TagResource",
      "kms:UntagResource", "kms:UpdateAlias", "kms:UpdateKeyDescription",
    ]
    principals {
      type        = "AWS"
      identifiers = ["arn:${local.partition}:iam::${local.account_id}:root"]
    }
  }

  statement {
    sid       = "CloudWatchLogsUsesKeyForThisModule"
    effect    = "Allow"
    resources = ["*"]
    actions   = ["kms:Encrypt", "kms:Decrypt", "kms:ReEncryptFrom", "kms:ReEncryptTo", "kms:GenerateDataKey", "kms:GenerateDataKeyWithoutPlaintext", "kms:DescribeKey"]
    principals {
      type        = "Service"
      identifiers = ["logs.${local.region}.amazonaws.com"]
    }
    condition {
      test     = "ArnLike"
      variable = "kms:EncryptionContext:aws:logs:arn"
      values = [
        "arn:${local.partition}:logs:${local.region}:${local.account_id}:log-group:/aws/lambda/${local.prefix}-*",
        "arn:${local.partition}:logs:${local.region}:${local.account_id}:log-group:/aws/apigateway/${local.prefix}-*",
      ]
    }
  }

  # EventBridge writes FollowUpPlanned events it couldn't deliver to the encrypted dead-letter queue.
  statement {
    sid       = "EventBridgeWritesDeadLetterQueue"
    effect    = "Allow"
    resources = ["*"]
    actions   = ["kms:GenerateDataKey", "kms:Decrypt"]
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

resource "aws_kms_key" "reminders" {
  description             = "CareConnect ${var.deployment_name} 10-proactive-engagement"
  enable_key_rotation     = true
  deletion_window_in_days = 7
  policy                  = data.aws_iam_policy_document.kms.json
}

resource "aws_kms_alias" "reminders" {
  name          = "alias/${local.prefix}-reminders"
  target_key_id = aws_kms_key.reminders.key_id
}
