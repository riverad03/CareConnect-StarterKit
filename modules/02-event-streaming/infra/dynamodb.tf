# Idempotency records: one item per wrap-up and one per planned task. See
# src/followup/store.py. Items expire after idempotency_ttl_days.

resource "aws_dynamodb_table" "followup" {
  #checkov:skip=CKV_AWS_28:Demo-only. The table holds short-lived idempotency records; point-in-time recovery adds cost.
  name         = "${local.prefix}-followup"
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
    kms_key_arn = aws_kms_key.followup.arn
  }

  point_in_time_recovery {
    enabled = false
  }

  deletion_protection_enabled = false # demo-only: teardown must remove everything
}
