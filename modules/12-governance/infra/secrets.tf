# The Genesys Cloud OAuth client every CareConnect deploy uses (CX as Code,
# scripts/genesys_env.sh). Terraform creates the secret but never its value:
# set it with `python -m governance.set_secret` so the credentials stay out
# of Terraform state.

resource "aws_secretsmanager_secret" "genesys_oauth" {
  #checkov:skip=CKV2_AWS_57:The OAuth client secret is rotated in Genesys Cloud, then stored again with set_secret.
  name        = local.secret_name
  description = "CareConnect ${var.deployment_name}: Genesys Cloud OAuth client (client credentials). Value set outside Terraform."
  kms_key_id  = aws_kms_key.governance.arn
  # Demo-only: delete immediately on teardown. The value can be set again with set_secret.
  recovery_window_in_days = 0
}

data "aws_iam_policy_document" "genesys_oauth" {
  statement {
    sid       = "DenyOutsideAccount"
    effect    = "Deny"
    actions   = ["secretsmanager:*"]
    resources = ["*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "StringNotEquals"
      variable = "aws:PrincipalAccount"
      values   = [local.account_id]
    }
  }

  statement {
    sid       = "DenyWithoutTls"
    effect    = "Deny"
    actions   = ["secretsmanager:*"]
    resources = ["*"]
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

resource "aws_secretsmanager_secret_policy" "genesys_oauth" {
  secret_arn = aws_secretsmanager_secret.genesys_oauth.arn
  policy     = data.aws_iam_policy_document.genesys_oauth.json
}
