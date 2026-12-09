# One record per triage: conversation ID, patient reference, level, rule IDs,
# summary status, outcome and times. No patient text and no summary. The state
# machine writes it directly (Step Functions' DynamoDB integration, no Lambda).
resource "aws_dynamodb_table" "triage" {
  #checkov:skip=CKV_AWS_28:Demo-only. Records are short-lived (TTL) IDs and outcomes; point-in-time recovery adds cost.
  #checkov:skip=CKV2_AWS_16:On-demand billing; auto scaling doesn't apply.
  name         = "${local.prefix}-triage"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "conversation_id"

  attribute {
    name = "conversation_id"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  server_side_encryption {
    enabled     = true
    kms_key_arn = aws_kms_key.triage.arn
  }

  deletion_protection_enabled = false # demo-only: teardown removes it
}
