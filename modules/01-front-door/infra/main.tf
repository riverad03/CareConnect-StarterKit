data "aws_caller_identity" "current" {}

locals {
  module = "01-front-door"
  prefix = "careconnect-${var.deployment_name}-01"
  build  = "${path.module}/.build"

  # Module 08's data actions: the override variable, or module 08's SSM outputs.
  ehr_ssm_path = "/careconnect/${var.deployment_name}/08-ehr-data"
  ehr_params   = zipmap(data.aws_ssm_parameters_by_path.ehr.names, data.aws_ssm_parameters_by_path.ehr.values)
  ehr_names    = jsondecode(lookup(local.ehr_params, "${local.ehr_ssm_path}/data_action_names", "{}"))
  # Published flows bind data actions by ID. When module 08 recreates an
  # action (same name, new ID), this changes and the flows are republished.
  ehr_action_ids = lookup(local.ehr_params, "${local.ehr_ssm_path}/data_action_ids", "")
  ehr = var.ehr_data_actions != null ? var.ehr_data_actions : {
    category = lookup(local.ehr_params, "${local.ehr_ssm_path}/data_action_category", "")
    names = {
      verify_patient      = lookup(local.ehr_names, "verify_patient", "")
      get_patient_context = lookup(local.ehr_names, "get_patient_context", "")
    }
  }

  verification = var.verification
  all_factors  = distinct(concat(var.verification.primary_factors, var.verification.disambiguation_factors))

  # Queue names in Genesys Cloud carry the deployment, so they never collide
  # with existing queues and teardown removes only what this module made.
  queue_names = { for q in var.queues : q.id => "${q.name} (${var.deployment_name})" }

  required_prompts = concat(
    ["ask_intent", "intent_retry", "confirm_intent", "not_found_retry", "verified", "handoff"],
    [for f in local.all_factors : "ask_${f}"],
  )
  missing_prompts = [for p in local.required_prompts : p if !contains(keys(var.prompts), p)]
  unknown_routes  = [for r in concat([for i in var.intents : i.route_to], [var.fallback_intent.route_to, var.unverified_route_to]) : r if !contains(keys(local.queue_names), r)]

  bot_flow_name     = "CareConnect Front Door Bot (${var.deployment_name})"
  inbound_flow_name = "CareConnect Front Door (${var.deployment_name})"

  # Genesys Cloud region -> API domain and Messenger environment name.
  # Domains must match DOMAINS in shared/python/careconnect_lib/genesys.py
  # (scripts/tests/test_region_maps.py checks this).
  regions = {
    "us-east-1"      = { domain = "mypurecloud.com", environment = "prod" }
    "us-east-2"      = { domain = "use2.us-gov-pure.cloud", environment = "prod-use2" }
    "us-west-2"      = { domain = "usw2.pure.cloud", environment = "prod-usw2" }
    "ca-central-1"   = { domain = "cac1.pure.cloud", environment = "prod-cac1" }
    "sa-east-1"      = { domain = "sae1.pure.cloud", environment = "prod-sae1" }
    "eu-west-1"      = { domain = "mypurecloud.ie", environment = "prod-euw1" }
    "eu-west-2"      = { domain = "euw2.pure.cloud", environment = "prod-euw2" }
    "eu-central-1"   = { domain = "mypurecloud.de", environment = "prod-euc1" }
    "eu-central-2"   = { domain = "euc2.pure.cloud", environment = "prod-euc2" }
    "ap-south-1"     = { domain = "aps1.pure.cloud", environment = "prod-aps1" }
    "ap-northeast-1" = { domain = "mypurecloud.jp", environment = "prod-apne1" }
    "ap-northeast-2" = { domain = "apne2.pure.cloud", environment = "prod-apne2" }
    "ap-northeast-3" = { domain = "apne3.pure.cloud", environment = "prod-apne3" }
    "ap-southeast-2" = { domain = "mypurecloud.com.au", environment = "prod-apse2" }
    "me-central-1"   = { domain = "mec1.pure.cloud", environment = "prod-mec1" }
  }
  genesys = local.regions[var.genesys_region]
}

data "aws_ssm_parameters_by_path" "ehr" {
  path = local.ehr_ssm_path
}

resource "terraform_data" "checks" {
  input = local.ehr

  lifecycle {
    precondition {
      condition     = var.aws_account_id == null || var.aws_account_id == data.aws_caller_identity.current.account_id
      error_message = "Your AWS credentials point at a different account than aws_account_id."
    }
    precondition {
      condition     = local.ehr.category != "" && local.ehr.names.verify_patient != "" && local.ehr.names.get_patient_context != ""
      error_message = "Module 08's data actions weren't found. Deploy 08-ehr-data first (same deployment name), or set ehr_data_actions."
    }
    precondition {
      condition     = length(local.missing_prompts) == 0
      error_message = "The scenario pack is missing prompts: ${join(", ", local.missing_prompts)}."
    }
    precondition {
      condition     = !local.procedure_slot || (length(var.procedures) > 0 && alltrue([for i in var.intents : alltrue([for t in i.procedure_templates : strcontains(t, "{procedure}")])]))
      error_message = "An intent has procedure_templates, so the scenario needs procedures, and each template must contain {procedure}."
    }
    precondition {
      condition     = length(local.unknown_routes) == 0
      error_message = "Intents route to queues that aren't defined: ${join(", ", local.unknown_routes)}."
    }
    precondition {
      condition     = contains(keys(local.regions), var.genesys_region)
      error_message = "Unknown Genesys Cloud region."
    }
    precondition {
      condition     = var.frontdoor_voice_number == null || (contains(keys(local.queue_names), var.frontdoor_voice_route_to) && alltrue([for p in local.voice_prompts : contains(keys(var.prompts), p)]))
      error_message = "The voice entry needs frontdoor.voice.route_to (frontdoor_voice_route_to) to be a scenario queue, and the prompts ${join(", ", local.voice_prompts)}."
    }
    precondition {
      condition = var.frontdoor_voice_number == null || (
        var.voice != null && local.red_flag != null &&
        contains(keys(var.verification_profiles), try(var.voice.verification_profile, "")) &&
        contains(keys(local.queue_names), try(var.voice.not_understood_route_to, ""))
      )
      error_message = "The voice front door needs the scenario's voice settings, red_flags and red_flag_routing, a verification profile from verification_profiles (module 08 must have the same), and a not_understood_route_to queue."
    }
    precondition {
      condition = var.frontdoor_voice_number == null || var.voice == null ? true : alltrue([
        for f in try(var.verification_profiles[var.voice.verification_profile].primary_factors, []) :
        contains(keys(local.keypad_formats), f) && contains(keys(var.prompts), "voice_ask_${f}")
      ])
      error_message = "Every factor in the voice verification profile must be one the keypad can collect (${join(", ", keys(local.keypad_formats))}) and have a voice_ask_<factor> prompt."
    }
  }
}
