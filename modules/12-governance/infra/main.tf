data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_region" "current" {}

locals {
  module      = "12-governance"
  prefix      = "careconnect-${var.deployment_name}-12"
  log_prefix  = "/careconnect/${var.deployment_name}/${local.module}"
  ssm_prefix  = "/careconnect/${var.deployment_name}/${local.module}"
  account_id  = data.aws_caller_identity.current.account_id
  partition   = data.aws_partition.current.partition
  region      = data.aws_region.current.region
  secret_name = "careconnect/${var.deployment_name}/genesys-oauth"
  trail_name  = "${local.prefix}-trail"
}

resource "terraform_data" "account_guard" {
  input = local.account_id

  lifecycle {
    precondition {
      condition     = var.aws_account_id == null || var.aws_account_id == local.account_id
      error_message = "Your AWS credentials point at a different account than aws_account_id."
    }
  }
}
