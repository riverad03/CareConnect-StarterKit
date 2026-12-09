data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_region" "current" {}

locals {
  # Module 03 turns writes on from the parameters file (ehr.write_operations).
  writes_enabled = var.enable_write_operations || var.ehr_write_operations

  module     = "08-ehr-data"
  prefix     = "careconnect-${var.deployment_name}-08"
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition
  region     = data.aws_region.current.region

  # Everything the Lambda functions need to know about the story, as one JSON
  # environment variable. The values come from the scenario pack.
  ehr_config = jsonencode({
    verification          = var.verification
    verification_profiles = var.verification_profiles
    medication_requests   = var.medication_requests
    appointments          = var.appointments
    # Optional step 2 features; null when the scenario doesn't word them.
    diagnostic_reports     = var.diagnostic_reports
    communication_requests = var.communication_requests
    confirmation           = var.confirmation
    session_ttl_minutes    = var.session_ttl_minutes
    # Prior authorization (module 04). null when the scenario has no step 3.
    prior_authorization = length(var.plans) == 0 ? null : {
      plans        = var.plans
      payer_map    = var.payer_map
      default_plan = var.default_plan
      facts        = var.facts
      procedures   = var.procedures
      case         = var.case
    }
  })

  # Genesys data actions. get_coverage_summary is a read too, but only AWS
  # callers (module 04's bridge) use it, so it isn't a data action.
  # Optional features get data actions only when the scenario configures them.
  read_operations = concat(
    ["verify_patient", "get_patient_context"],
    var.medication_requests == null ? [] : ["list_active_medications"],
    ["list_available_slots"],
    var.diagnostic_reports == null ? [] : ["list_diagnostic_reports"],
  )
  write_operations = concat(
    var.medication_requests == null ? [] : ["prepare_medication_request"],
    ["prepare_appointment", "confirm_change"],
    var.case == null ? [] : ["prepare_case"],
    var.communication_requests == null ? [] : ["prepare_communication_request"],
  )
}

# ServiceNow connector (optional). It publishes its function's ARN; the write
# function invokes it when a patient confirms a benefits case.
data "aws_ssm_parameter" "servicenow_case_function" {
  count = var.connectors_servicenow_enabled ? 1 : 0
  name  = "/careconnect/${var.deployment_name}/servicenow/case_function_arn"
}

locals {
  case_sink_function_arn = var.connectors_servicenow_enabled ? nonsensitive(data.aws_ssm_parameter.servicenow_case_function[0].value) : null
}

# Optional guard against deploying into the wrong AWS account.
resource "terraform_data" "account_guard" {
  input = local.account_id

  lifecycle {
    precondition {
      condition     = var.aws_account_id == null || var.aws_account_id == local.account_id
      error_message = "Your AWS credentials point at a different account than aws_account_id."
    }
  }
}
