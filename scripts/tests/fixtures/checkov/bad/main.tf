# Fixture for scripts/tests/test_checkov_policy.py. Must FAIL CKV_CC_1 and CKV_CC_2.

variable "table_arn" {
  type = string
}

data "aws_iam_policy_document" "wildcard_service" {
  statement {
    actions   = ["dynamodb:*"]
    resources = [var.table_arn]
  }
}

resource "aws_iam_policy" "partial_wildcard_inline" {
  name = "fixture"
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = ["s3:Get*"], Resource = var.table_arn }]
  })
}
