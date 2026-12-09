data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_region" "current" {}

locals {
  module     = "06-transcription-sentiment"
  prefix     = "careconnect-${var.deployment_name}-06"
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition
  region     = data.aws_region.current.region

  # Module 12's outputs (SSM). The data source marks every value sensitive;
  # these are ARNs and a policy document, never secrets.
  governance_path     = "/careconnect/${var.deployment_name}/12-governance"
  governance          = zipmap(data.aws_ssm_parameters_by_path.governance.names, nonsensitive(data.aws_ssm_parameters_by_path.governance.values))
  credentials_arn     = var.genesys_secret_arn != null ? var.genesys_secret_arn : lookup(local.governance, "${local.governance_path}/genesys_secret_arn", "")
  credentials_key_arn = var.genesys_secret_kms_key_arn != null ? var.genesys_secret_kms_key_arn : lookup(local.governance, "${local.governance_path}/kms_key_arn", "")

  # ------------------------------------------------------------ the integration point
  # Genesys Cloud names the partner event source after your org and the suffix.
  event_source_suffix = "${local.prefix}-transcripts"
  event_source_name   = "aws.partner/genesys.com/cloud/${var.genesys_org_id}/${local.event_source_suffix}"

  transcripts_config = jsonencode({
    genesys_region        = var.genesys_region
    genesys_credentials   = local.credentials_arn
    insights_bus          = aws_cloudwatch_event_bus.insights.name
    retention_hours       = var.retention_hours
    min_entity_confidence = var.min_entity_confidence
  })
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
      error_message = "Module 12's Genesys OAuth secret wasn't found. Deploy 12-governance first (same deployment name), or set genesys_secret_arn and genesys_secret_kms_key_arn."
    }
  }
}

# Read-only: fail early, with instructions, if the org doesn't allow queue-level,
# low-latency transcription. Module 06 never changes the org setting: it's
# shared by every queue in the org.
resource "terraform_data" "org_transcription_setting" {
  count = var.check_org_settings && var.transcription_genesys_events ? 1 : 0
  input = abspath("${path.module}/../src/transcripts/check_org.py")

  provisioner "local-exec" {
    command = "python3 \"${self.input}\""
  }
}
