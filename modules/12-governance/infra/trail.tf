# Optional CloudTrail trail (governance_create_trail = true). Most accounts
# already have one; the governance scan reports trail coverage either way.

resource "aws_s3_bucket" "trail" {
  #checkov:skip=CKV_AWS_18:Demo-only. Access logging for the audit bucket would need another bucket.
  #checkov:skip=CKV_AWS_21:Demo-only. Log file validation protects integrity; versioning would keep deleted logs billable.
  #checkov:skip=CKV_AWS_144:Demo-only. No cross-Region replication.
  #checkov:skip=CKV2_AWS_62:No event notifications needed.
  count         = var.governance_create_trail ? 1 : 0
  bucket        = "${local.prefix}-trail-${local.account_id}"
  force_destroy = true # demo-only: teardown removes the logs too
}

resource "aws_s3_bucket_public_access_block" "trail" {
  count                   = var.governance_create_trail ? 1 : 0
  bucket                  = aws_s3_bucket.trail[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "trail" {
  count  = var.governance_create_trail ? 1 : 0
  bucket = aws_s3_bucket.trail[0].id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "trail" {
  count  = var.governance_create_trail ? 1 : 0
  bucket = aws_s3_bucket.trail[0].id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.governance.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "trail" {
  count  = var.governance_create_trail ? 1 : 0
  bucket = aws_s3_bucket.trail[0].id
  rule {
    id     = "expire"
    status = "Enabled"
    filter {}
    expiration {
      days = 30
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

data "aws_iam_policy_document" "trail_bucket" {
  count = var.governance_create_trail ? 1 : 0

  statement {
    sid       = "CloudTrailChecksAcl"
    effect    = "Allow"
    actions   = ["s3:GetBucketAcl"]
    resources = [aws_s3_bucket.trail[0].arn]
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

  statement {
    sid       = "CloudTrailWrites"
    effect    = "Allow"
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.trail[0].arn}/AWSLogs/${local.account_id}/*"]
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

  statement {
    sid       = "DenyWithoutTls"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.trail[0].arn, "${aws_s3_bucket.trail[0].arn}/*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "trail" {
  count  = var.governance_create_trail ? 1 : 0
  bucket = aws_s3_bucket.trail[0].id
  policy = data.aws_iam_policy_document.trail_bucket[0].json
}

resource "aws_cloudtrail" "trail" {
  #checkov:skip=CKV_AWS_252:No SNS notifications needed for a demo trail.
  #checkov:skip=CKV2_AWS_10:Demo-only. CloudWatch Logs delivery would add cost; S3 and Event history are enough.
  count                         = var.governance_create_trail ? 1 : 0
  name                          = local.trail_name
  s3_bucket_name                = aws_s3_bucket.trail[0].id
  kms_key_id                    = aws_kms_key.governance.arn
  is_multi_region_trail         = true
  include_global_service_events = true
  enable_log_file_validation    = true

  # Optional: guardrail evaluations as data events (extra cost). With advanced
  # selectors, management events need their own selector to stay recorded.
  dynamic "advanced_event_selector" {
    for_each = var.governance_guardrail_data_events ? [1] : []
    content {
      name = "Management events"
      field_selector {
        field  = "eventCategory"
        equals = ["Management"]
      }
    }
  }

  dynamic "advanced_event_selector" {
    for_each = var.governance_guardrail_data_events ? [1] : []
    content {
      name = "Bedrock guardrail evaluations"
      field_selector {
        field  = "eventCategory"
        equals = ["Data"]
      }
      field_selector {
        field  = "resources.type"
        equals = ["AWS::Bedrock::Guardrail"]
      }
    }
  }

  depends_on = [aws_s3_bucket_policy.trail]
}
