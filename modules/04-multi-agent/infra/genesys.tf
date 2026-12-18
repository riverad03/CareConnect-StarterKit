# ----------------------------------------------------------------- the check_prior_authorization data action
#
# A Web Services Data Actions integration with a User Defined credential
# holding the shared key, and one action. Its contract comes straight from
# ../schemas, so the bridge and Genesys Cloud always agree. Module 03 adds it
# to its AVA as a tool when this module is deployed.

locals {
  data_action_category = "CareConnect prior authorization"
  check_action_name    = "CareConnect prior authorization - check_prior_authorization (${var.deployment_name})"
}

resource "genesyscloud_integration_credential" "pa" {
  name                 = "${local.prefix}-pa-api-key"
  credential_type_name = "userDefined"
  fields               = { apiKey = random_password.api_key.result }
}

resource "genesyscloud_integration" "pa" {
  intended_state   = "ENABLED"
  integration_type = "custom-rest-actions"
  config {
    name        = "CareConnect prior authorization (${var.deployment_name})"
    properties  = jsonencode({})
    advanced    = jsonencode({})
    credentials = { basicAuth = genesyscloud_integration_credential.pa.id }
    notes       = "CareConnect 04-multi-agent: the AVA's check_prior_authorization tool (A2A bridge). Demo only."
  }
  depends_on = [aws_apigatewayv2_stage.pa, aws_lambda_permission.api, terraform_data.checks]
}

resource "genesyscloud_integration_action" "check" {
  name           = local.check_action_name
  category       = local.data_action_category
  integration_id = genesyscloud_integration.pa.id
  # Digital bot flows (where module 03's AVA runs) can't call secure data actions.
  # The input is an opaque patient reference and a procedure ID; the output holds
  # no identifiers. Acceptable only because CareConnect uses synthetic data.
  secure          = false
  contract_input  = jsonencode(jsondecode(file("${path.module}/../schemas/check_prior_authorization.input.schema.json")))
  contract_output = jsonencode(jsondecode(file("${path.module}/../schemas/check_prior_authorization.output.schema.json")))

  config_request {
    request_url_template = "${aws_apigatewayv2_api.pa.api_endpoint}/prior-auth"
    request_type         = "POST"
    request_template     = "$${input.rawRequest}"
    headers = {
      (local.api_key_header) = "$${credentials.apiKey}"
      "Content-Type"         = "application/json"
    }
  }

  config_response {
    translation_map          = {}
    translation_map_defaults = {}
    success_template         = "$${rawResult}"
  }
}
# ----------------------------------------------------------------- evidence investigation: the version 2 data actions (off by default)
#
# Two more actions on the same integration, created only when investigation.enabled is true, and never touching the version 1
# action above: version 1's contract, route and AVA tool stay exactly as they are. Their contracts come from ../schemas, like the
# version 1 action's, so the bridge and Genesys Cloud agree.
#   check_prior_authorization_v2   the check: answers final, pending_review, needs_info, unresolved, not_found or unavailable
#   get_investigation_result       asks again about an earlier check by its task ID (the verified patient reference must match)
# Nothing here changes the AVA. The AVA belongs to module 03: it switches to these actions, with new instructions, in one change
# of its own, after this module is applied (see the rollback order in the README).
locals {
  check_v2_action_name = "CareConnect prior authorization - check_prior_authorization_v2 (${var.deployment_name})"
  result_action_name   = "CareConnect prior authorization - get_investigation_result (${var.deployment_name})"
  investigation_actions = var.investigation_enabled ? {
    check_v2 = { name = local.check_v2_action_name, path = "/v2/prior-auth", input = "investigation_request" }
    result   = { name = local.result_action_name, path = "/v2/prior-auth/result", input = "investigation_result_request" }
  } : {}
}
resource "genesyscloud_integration_action" "investigation" {
  for_each       = local.investigation_actions
  name           = each.value.name
  category       = local.data_action_category
  integration_id = genesyscloud_integration.pa.id
  # Same reason as version 1: digital bot flows can't call secure data actions. The input is an opaque patient reference and
  # a procedure or task ID; the output holds no patient identifiers. Acceptable only because CareConnect uses synthetic data.
  secure          = false
  contract_input  = jsonencode(jsondecode(file("${path.module}/../schemas/${each.value.input}.schema.json")))
  contract_output = jsonencode(jsondecode(file("${path.module}/../schemas/investigation_response.schema.json")))
  config_request {
    request_url_template = "${aws_apigatewayv2_api.pa.api_endpoint}${each.value.path}"
    request_type         = "POST"
    request_template     = "$${input.rawRequest}"
    headers = {
      (local.api_key_header) = "$${credentials.apiKey}"
      "Content-Type"         = "application/json"
    }
  }
  config_response {
    translation_map          = {}
    translation_map_defaults = {}
    success_template         = "$${rawResult}"
  }
}

