# Customer-managed key for this module's stored data: the assist table, the
# queues, the knowledge base documents and vectors, the Lambda environment and
# the functions' logs.

locals {
  summary_rule_arn = "arn:${local.partition}:events:${local.region}:${local.account_id}:rule/${local.insights_bus_name}/${local.prefix}-call-ended"
  suggest_rule_arn = "arn:${local.partition}:events:${local.region}:${local.account_id}:rule/${local.insights_bus_name}/${local.prefix}-utterances"
}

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
      values   = ["arn:${local.partition}:logs:${local.region}:${local.account_id}:log-group:/aws/lambda/${local.prefix}-*"]
    }
  }

  # EventBridge sends CallEnded to the encrypted summary queue, and events it
  # couldn't deliver to the encrypted dead-letter queue.
  statement {
    sid       = "EventBridgeWritesQueues"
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
      values   = [local.summary_rule_arn, local.suggest_rule_arn]
    }
  }

  # S3 Vectors maintains the index in the background with this key.
  statement {
    sid       = "S3VectorsMaintainsIndex"
    effect    = "Allow"
    resources = ["*"]
    actions   = ["kms:Decrypt"]
    principals {
      type        = "Service"
      identifiers = ["indexing.s3vectors.amazonaws.com"]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      # The bucket and its indexes (the request comes from the index ARN).
      values = [
        "arn:${local.partition}:s3vectors:${local.region}:${local.account_id}:bucket/${local.vector_bucket_name}",
        "arn:${local.partition}:s3vectors:${local.region}:${local.account_id}:bucket/${local.vector_bucket_name}/*",
      ]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_kms_key" "assist" {
  description             = "CareConnect ${var.deployment_name} 07-agent-assist (AI suggestions and summaries for synthetic calls)"
  enable_key_rotation     = true
  deletion_window_in_days = 7
  policy                  = data.aws_iam_policy_document.kms.json
}

resource "aws_kms_alias" "assist" {
  name          = "alias/${local.prefix}-assist"
  target_key_id = aws_kms_key.assist.key_id
}
