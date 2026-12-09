# One table holds FHIR-shaped records, verification lookups, sessions,
# pending confirmations and booked slots. See src/ehr/backends/dynamodb.py.

resource "aws_dynamodb_table" "ehr" {
  #checkov:skip=CKV_AWS_28:Demo-only. Point-in-time recovery adds cost; the data is synthetic and reloadable with the loader.
  name         = "${local.prefix}-ehr"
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
    kms_key_arn = aws_kms_key.ehr.arn
  }

  point_in_time_recovery {
    enabled = false
  }

  deletion_protection_enabled = false # demo-only: teardown must remove everything
}
