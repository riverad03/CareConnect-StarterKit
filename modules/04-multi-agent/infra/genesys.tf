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
