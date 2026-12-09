data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_region" "current" {}

locals {
  connector     = "servicenow"
  prefix        = "careconnect-${var.deployment_name}-servicenow"
  account_id    = data.aws_caller_identity.current.account_id
  partition     = data.aws_partition.current.partition
  region        = data.aws_region.current.region
  build         = "${path.module}/.build"
  function_name = "${local.prefix}-case"

  # The builder's existing secret, or the one created here (empty until filled in).
  use_existing_secret = var.connectors_servicenow_credentials_secret_name != null
  secret_arn          = local.use_existing_secret ? data.aws_secretsmanager_secret.existing[0].arn : aws_secretsmanager_secret.credentials[0].arn
  # An existing secret may use its own key; grant decrypt through Secrets Manager for it.
  secret_key_arns = local.use_existing_secret ? compact([data.aws_secretsmanager_secret.existing[0].kms_key_id]) : [aws_kms_key.connector.arn]
}

resource "terraform_data" "checks" {
  input = local.account_id

  lifecycle {
    precondition {
      condition     = var.aws_account_id == null || var.aws_account_id == local.account_id
      error_message = "Your AWS credentials point at a different account than aws_account_id."
    }
    precondition {
      condition     = var.connectors_servicenow_enabled
      error_message = "connectors.servicenow.enabled is false. Set it to true in your parameters file (or terraform.tfvars) to deploy this connector."
    }
  }
}
