# Fixture for scripts/tests/test_checkov_policy.py. Must PASS CKV_CC_1 and CKV_CC_2.

variable "table_arn" {
  type = string
}

data "aws_iam_policy_document" "scoped" {
  statement {
    actions   = ["dynamodb:GetItem", "dynamodb:Query"]
    resources = [var.table_arn]
  }

  # Wildcards are fine in Deny statements.
  statement {
    effect    = "Deny"
    actions   = ["*"]
    resources = [var.table_arn]
  }
}

resource "aws_iam_policy" "scoped_inline" {
  name = "fixture"
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = ["dynamodb:GetItem"], Resource = var.table_arn }]
  })
}
