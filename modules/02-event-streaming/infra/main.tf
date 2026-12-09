data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_region" "current" {}

locals {
  module     = "02-event-streaming"
  prefix     = "careconnect-${var.deployment_name}-02"
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition
  region     = data.aws_region.current.region

  # ------------------------------------------------------------ other modules' outputs (SSM)
  frontdoor_path  = "/careconnect/${var.deployment_name}/01-front-door"
  governance_path = "/careconnect/${var.deployment_name}/12-governance"
  # The data source marks every value sensitive. These are String parameters
  # holding Genesys object IDs, ARNs and a policy document, never secrets.
  frontdoor  = zipmap(data.aws_ssm_parameters_by_path.frontdoor.names, nonsensitive(data.aws_ssm_parameters_by_path.frontdoor.values))
  governance = zipmap(data.aws_ssm_parameters_by_path.governance.names, nonsensitive(data.aws_ssm_parameters_by_path.governance.values))

  # Wrap-up codes: var.wrapup_code_ids, else module 01's, else this module's own
  # stand-ins (infra/standins.tf), so 02 can be tried without module 01.
  frontdoor_codes = jsondecode(lookup(local.frontdoor, "${local.frontdoor_path}/wrapup_code_ids", "{}"))
  use_standins    = var.wrapup_code_ids == null && length(local.frontdoor_codes) == 0
  wrapup_code_ids = (var.wrapup_code_ids != null ? var.wrapup_code_ids
    : !local.use_standins ? local.frontdoor_codes
  : { for k, c in genesyscloud_routing_wrapupcode.standin : k => c.id })
  # Module 12's OAuth client for Genesys Cloud (Secrets Manager) and the key that encrypts it.
  credentials_arn     = var.genesys_secret_arn != null ? var.genesys_secret_arn : lookup(local.governance, "${local.governance_path}/genesys_secret_arn", "")
  credentials_key_arn = var.genesys_secret_kms_key_arn != null ? var.genesys_secret_kms_key_arn : lookup(local.governance, "${local.governance_path}/kms_key_arn", "")

  # Scenario keys that create tasks or reminders, and the ones without a Genesys code.
  active_keys   = [for k, v in var.follow_up : k if length(v.tasks) + length(v.reminders) > 0]
  unmapped_keys = [for k in local.active_keys : k if !contains(keys(local.wrapup_code_ids), k)]

  # ------------------------------------------------------------ the integration point
  # Genesys Cloud names the partner event source after your org and the suffix.
  event_source_suffix = "${local.prefix}-events"
  event_source_name   = "aws.partner/genesys.com/cloud/${var.genesys_org_id}/${local.event_source_suffix}"

  # Everything the function knows about the story, keyed by Genesys wrap-up code ID.
  followup_config = jsonencode({
    wrapup_codes = {
      for key, entry in var.follow_up : local.wrapup_code_ids[key] => {
        key       = key
        tasks     = entry.tasks
        reminders = entry.reminders
      } if contains(local.active_keys, key) && contains(keys(local.wrapup_code_ids), key)
    }
    unknown_wrap_up_code = var.unknown_wrap_up_code
    worktype_id          = genesyscloud_task_management_worktype.care_plan.id
    workbin_id           = genesyscloud_task_management_workbin.followup.id
    genesys_region       = var.genesys_region
    genesys_credentials  = local.credentials_arn
    followup_bus         = aws_cloudwatch_event_bus.followup.name
    idempotency_ttl_days = var.idempotency_ttl_days
  })

  # The rule only lets these codes through. Codes with no tasks or reminders
  # are left out, so they don't invoke the function at all.
  matched_code_ids = [for k in local.active_keys : local.wrapup_code_ids[k] if contains(keys(local.wrapup_code_ids), k)]
}

data "aws_ssm_parameters_by_path" "frontdoor" {
  path = local.frontdoor_path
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
    precondition {
      condition     = length(local.unmapped_keys) == 0
      error_message = "No Genesys Cloud wrap-up code for: ${join(", ", local.unmapped_keys)}. Deploy 01-front-door with the same scenario pack, or set wrapup_code_ids."
    }
    precondition {
      condition     = length(local.matched_code_ids) > 0
      error_message = "No wrap-up code creates tasks or reminders, so there's nothing for this module to do."
    }
  }
}
