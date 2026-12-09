# The agent's code package (built by src/build_agent.py) and the scenario's
# rules and wording, which the agent reads at start. Versioned, because the
# runtime points at an exact object version: a new package or new rules give
# the runtime a new version.
resource "aws_s3_bucket" "agent" {
  #checkov:skip=CKV_AWS_18:Demo-only. Access logging would need a second bucket; the objects are code and fictional rules.
  #checkov:skip=CKV_AWS_144:Demo-only. Cross-Region replication isn't needed for a rebuildable package.
  #checkov:skip=CKV2_AWS_62:Demo-only. Nothing reacts to object events.
  bucket_prefix = "${local.prefix}-agent-"
  force_destroy = true # demo-only: teardown removes every version too
}

resource "aws_s3_bucket_versioning" "agent" {
  bucket = aws_s3_bucket.agent.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "agent" {
  bucket = aws_s3_bucket.agent.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.agent.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "agent" {
  bucket                  = aws_s3_bucket.agent.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "agent" {
  bucket = aws_s3_bucket.agent.id
  rule {
    id     = "expire-old-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days = 7
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
  depends_on = [aws_s3_bucket_versioning.agent]
}

data "aws_iam_policy_document" "bucket" {
  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.agent.arn, "${aws_s3_bucket.agent.arn}/*"]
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

resource "aws_s3_bucket_policy" "agent" {
  bucket     = aws_s3_bucket.agent.id
  policy     = data.aws_iam_policy_document.bucket.json
  depends_on = [aws_s3_bucket_public_access_block.agent]
}

resource "aws_s3_object" "agent_code" {
  bucket      = aws_s3_bucket.agent.id
  key         = "agent/agent.zip"
  source      = local.agent_zip
  source_hash = fileexists(local.agent_zip) ? filemd5(local.agent_zip) : null
  kms_key_id  = aws_kms_key.agent.arn
  depends_on  = [aws_s3_bucket_versioning.agent, aws_s3_bucket_server_side_encryption_configuration.agent, terraform_data.checks]
}

resource "aws_s3_object" "agent_config" {
  bucket       = aws_s3_bucket.agent.id
  key          = "agent/agent_config.json"
  content      = local.agent_config
  content_type = "application/json"
  kms_key_id   = aws_kms_key.agent.arn
  depends_on   = [aws_s3_bucket_versioning.agent, aws_s3_bucket_server_side_encryption_configuration.agent]
}
