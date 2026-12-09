# Module 12's own key: the shared secret, module 12's log groups, and the
# optional trail. Other modules keep their own keys.

data "aws_iam_policy_document" "kms" {
  #checkov:skip=CKV_AWS_111:Key policy. Resource "*" in a key policy means this key only.
  #checkov:skip=CKV_AWS_356:Key policy. Resource "*" in a key policy means this key only.
  #checkov:skip=CKV_AWS_109:Key policy. Account-root administration is the AWS-recommended default; IAM still decides who.

  statement {
    sid       = "AccountAdministersKey"
    effect    = "Allow"
    resources = ["*"]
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
    sid       = "CloudWatchLogsUsesKeyForModule12LogGroups"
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
      values   = ["arn:${local.partition}:logs:${local.region}:${local.account_id}:log-group:${local.log_prefix}/*"]
    }
  }

  dynamic "statement" {
    for_each = var.governance_create_trail ? [1] : []
    content {
      sid       = "CloudTrailEncryptsLogs"
      effect    = "Allow"
      resources = ["*"]
      actions   = ["kms:GenerateDataKey", "kms:DescribeKey"]
      principals {
        type        = "Service"
        identifiers = ["cloudtrail.amazonaws.com"]
      }
      condition {
        test     = "StringEquals"
        variable = "aws:SourceArn"
        values   = ["arn:${local.partition}:cloudtrail:${local.region}:${local.account_id}:trail/${local.trail_name}"]
      }
    }
  }
}

resource "aws_kms_key" "governance" {
  description             = "CareConnect ${var.deployment_name} 12-governance (shared secrets, governance logs)"
  enable_key_rotation     = true
  deletion_window_in_days = 7
  policy                  = data.aws_iam_policy_document.kms.json
}

resource "aws_kms_alias" "governance" {
  name          = "alias/${local.prefix}-governance"
  target_key_id = aws_kms_key.governance.key_id
}
