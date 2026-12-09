# The data lake: curated/ (one JSON object per conversation, by day) and
# results/ (Athena query results). Both expire on their own schedule.
resource "aws_s3_bucket" "lake" {
  #checkov:skip=CKV_AWS_18:Demo-only. Access logging would need a second bucket; the curated rows hold IDs and outcomes only.
  #checkov:skip=CKV_AWS_144:Demo-only. Cross-Region replication isn't needed; the data can be re-ingested.
  #checkov:skip=CKV2_AWS_62:Demo-only. Nothing reacts to object events.
  #checkov:skip=CKV_AWS_21:Demo-only. Versioning off: every row can be re-ingested, and old versions would outlive retention.
  bucket_prefix = "${local.prefix}-lake-"
  force_destroy = true # demo-only: teardown removes the data lake too
}

resource "aws_s3_bucket_server_side_encryption_configuration" "lake" {
  bucket = aws_s3_bucket.lake.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.lake.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "lake" {
  bucket                  = aws_s3_bucket.lake.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "lake" {
  bucket = aws_s3_bucket.lake.id
  rule {
    id     = "expire-curated"
    status = "Enabled"
    filter {
      prefix = "curated/"
    }
    expiration {
      days = var.insights_curated_retention_days
    }
  }
  rule {
    id     = "expire-results"
    status = "Enabled"
    filter {
      prefix = "results/"
    }
    expiration {
      days = var.insights_results_retention_days
    }
  }
  rule {
    id     = "abort-uploads"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

data "aws_iam_policy_document" "bucket" {
  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.lake.arn, "${aws_s3_bucket.lake.arn}/*"]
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

resource "aws_s3_bucket_policy" "lake" {
  bucket     = aws_s3_bucket.lake.id
  policy     = data.aws_iam_policy_document.bucket.json
  depends_on = [aws_s3_bucket_public_access_block.lake]
}
