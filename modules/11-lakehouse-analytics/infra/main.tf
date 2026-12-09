data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_region" "current" {}

locals {
  module     = "11-lakehouse-analytics"
  prefix     = "careconnect-${var.deployment_name}-11"
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition
  region     = data.aws_region.current.region
  build      = "${path.module}/.build"

  # Glue and Athena names allow letters, digits and underscores.
  glue_database = "careconnect_${replace(var.deployment_name, "-", "_")}_11"
  glue_table    = "conversations"

  # ------------------------------------------------------------ module 12's outputs (SSM)
  # The data source marks every value sensitive; these are names and ARNs, never secrets.
  # Each value takes its override variable when it's set (variables.tf, "other modules").
  governance_path     = "/careconnect/${var.deployment_name}/12-governance"
  governance          = zipmap(data.aws_ssm_parameters_by_path.governance.names, nonsensitive(data.aws_ssm_parameters_by_path.governance.values))
  credentials_arn     = var.genesys_secret_arn != null ? var.genesys_secret_arn : lookup(local.governance, "${local.governance_path}/genesys_secret_arn", "")
  credentials_key_arn = var.genesys_secret_kms_key_arn != null ? var.genesys_secret_kms_key_arn : lookup(local.governance, "${local.governance_path}/kms_key_arn", "")
}

data "aws_ssm_parameters_by_path" "governance" {
  path = local.governance_path
}

resource "terraform_data" "checks" {
  input = local.account_id

  lifecycle {
    precondition {
      condition     = var.aws_account_id == null || var.aws_account_id == local.account_id
      error_message = "Your AWS credentials point at a different account than aws_account_id."
    }
    precondition {
      condition     = local.credentials_arn != "" && local.credentials_key_arn != ""
      error_message = "Module 12's Genesys OAuth secret wasn't found. Deploy 12-governance first, with the same deployment name, or set genesys_secret_arn and genesys_secret_kms_key_arn."
    }
  }
}
