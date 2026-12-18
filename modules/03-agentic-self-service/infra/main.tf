data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_region" "current" {}

locals {
  module     = "03-agentic-self-service"
  prefix     = "careconnect-${var.deployment_name}-03"
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition
  region     = data.aws_region.current.region
  build      = "${path.module}/.build"

  # ------------------------------------------------------------ other modules' outputs (SSM)
  # The data sources mark every value sensitive; these are IDs, names and ARNs.
  outputs_of = {
    for m, d in data.aws_ssm_parameters_by_path.deps : m => zipmap(
    [for n in d.names : reverse(split("/", n))[0]], nonsensitive(d.values))
  }
  # Each value takes its override variable when it's set (variables.tf, "other modules").
  credentials_arn     = var.genesys_secret_arn != null ? var.genesys_secret_arn : lookup(local.outputs_of["12-governance"], "genesys_secret_arn", "")
  credentials_key_arn = var.genesys_secret_kms_key_arn != null ? var.genesys_secret_kms_key_arn : lookup(local.outputs_of["12-governance"], "kms_key_arn", "")
  ehr_action_ids      = var.ehr_data_actions != null ? var.ehr_data_actions.ids : jsondecode(lookup(local.outputs_of["08-ehr-data"], "data_action_ids", "{}"))
  ehr_action_names    = var.ehr_data_actions != null ? var.ehr_data_actions.names : jsondecode(lookup(local.outputs_of["08-ehr-data"], "data_action_names", "{}"))
  ehr_writes_enabled  = var.ehr_data_actions != null ? var.ehr_data_actions.write_operations_enabled : lookup(local.outputs_of["08-ehr-data"], "write_operations_enabled", "false") == "true"

  # Module 08 operations the AVA may use. The AVA can do nothing that isn't here.
  # It gets exactly the ones the scenario words (ava_spec.tools): a scenario
  # without a feature leaves its tools out.
  ehr_tools = ["get_patient_context", "list_active_medications", "prepare_medication_request",
    "list_available_slots", "prepare_appointment", "list_diagnostic_reports", "prepare_communication_request",
  "confirm_change"]
  enabled_ehr_tools = [for t in local.ehr_tools : t if contains(keys(var.ava_spec.tools), t)]
  missing_ehr_tools = [for t in local.enabled_ehr_tools : t if !contains(keys(local.ehr_action_ids), t)]
  known_tools       = concat(local.ehr_tools, ["request_handoff"])

  # ------------------------------------------------------------ optional: module 04's delegated check
  # On when module 04 is deployed (it publishes its data action) and the scenario
  # has the wording. Then the AVA gets two more tools: module 04's check, and
  # module 08's prepare_case for a person to follow up.
  delegate_outputs  = lookup(local.outputs_of, "04-multi-agent", {})
  delegate_action   = { id = lookup(local.delegate_outputs, "check_action_id", ""), name = lookup(local.delegate_outputs, "check_action_name", "") }
  delegated         = var.delegation != null && local.delegate_action.id != ""
  delegated_intents = local.delegated ? var.delegation.intents : []
  # Module 04's evidence investigation publishes "-" for these while it is off. Only real IDs, and the scenario's wording,
  # switch the AVA to the version 2 tools (rollback order: this module first, then module 04).
  check_v2_action  = { id = lookup(local.delegate_outputs, "check_v2_action_id", "-"), name = lookup(local.delegate_outputs, "check_v2_action_name", "-") }
  result_action    = { id = lookup(local.delegate_outputs, "result_action_id", "-"), name = lookup(local.delegate_outputs, "result_action_name", "-") }
  investigation    = local.delegated && var.investigation_ava != null && !contains(["", "-"], local.check_v2_action.id) && !contains(["", "-"], local.result_action.id)
  investigation_on = local.investigation ? [true] : []

  handoff_config = jsonencode({
    categories          = var.self_service.handoff_categories
    routes              = var.self_service.handoff_routes
    genesys_region      = var.genesys_region
    genesys_credentials = local.credentials_arn
  })
}

data "aws_ssm_parameters_by_path" "deps" {
  # 04-multi-agent is optional: an empty path means it isn't deployed.
  for_each = toset(["12-governance", "08-ehr-data", "04-multi-agent"])
  path     = "/careconnect/${var.deployment_name}/${each.key}"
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
    precondition {
      condition     = local.ehr_writes_enabled
      error_message = "Module 08's write data actions aren't deployed. Set ehr.write_operations: true (and secure_write_actions: false for web messaging), re-apply 08-ehr-data, then this module, or set ehr_data_actions."
    }
    precondition {
      condition     = length(local.missing_ehr_tools) == 0
      error_message = "Module 08 has no data action for: ${join(", ", local.missing_ehr_tools)}. Configure the matching features in the scenario pack's step 2 (steps/2-self-service.yaml), re-apply 08-ehr-data, then this module, or set ehr_data_actions."
    }
    precondition {
      condition     = alltrue([for t in keys(var.ava_spec.tools) : contains(local.known_tools, t)])
      error_message = "ava_spec.tools has wording for a tool this module doesn't know. Known tools: ${join(", ", local.known_tools)}."
    }
    precondition {
      condition     = alltrue([for t in ["get_patient_context", "confirm_change", "request_handoff"] : contains(keys(var.ava_spec.tools), t)])
      error_message = "ava_spec.tools needs wording for get_patient_context, confirm_change and request_handoff."
    }
    precondition {
      condition     = !contains(local.enabled_ehr_tools, "prepare_communication_request") || length(var.request_topics) > 0
      error_message = "ava_spec.tools words prepare_communication_request, but request_topics is empty. Set it from the scenario (steps/2-self-service.yaml#communication_requests.topics)."
    }
    precondition {
      condition     = !contains(local.enabled_ehr_tools, "list_available_slots") || length(var.appointment_services) > 0
      error_message = "ava_spec.tools words list_available_slots, but appointment_services is empty. Set it from the scenario (steps/2-self-service.yaml#appointments.services)."
    }
    precondition {
      condition     = !local.delegated || contains(keys(local.ehr_action_ids), "prepare_case")
      error_message = "Module 04 is deployed, but module 08 has no prepare_case data action. Re-apply 08-ehr-data with the step 3 scenario inputs (case), then this module."
    }
    precondition {
      condition     = !local.delegated || length(var.delegation_procedures) > 0
      error_message = "Module 04 is deployed, but delegation_procedures is empty. Set it from the scenario (steps/3-multi-agent.yaml#procedures)."
    }
  }
}
