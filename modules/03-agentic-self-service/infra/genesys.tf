# ----------------------------------------------------------------- the handoff data action
#
# A Web Services Data Actions integration with a User Defined credential
# holding the shared key, and one action: request_handoff. Its contract comes
# straight from ../schemas, so the function and Genesys Cloud always agree.

resource "genesyscloud_integration_credential" "handoff" {
  name                 = "${local.prefix}-handoff-api-key"
  credential_type_name = "userDefined"
  fields               = { apiKey = random_password.api_key.result }
}

resource "genesyscloud_integration" "handoff" {
  intended_state   = "ENABLED"
  integration_type = "custom-rest-actions"

  config {
    name        = "CareConnect self-service (${var.deployment_name})"
    properties  = jsonencode({})
    advanced    = jsonencode({})
    credentials = { basicAuth = genesyscloud_integration_credential.handoff.id }
    notes       = "CareConnect 03-agentic-self-service: the AVA's handoff tool. Demo only."
  }

  depends_on = [aws_apigatewayv2_stage.handoff, aws_lambda_permission.api, terraform_data.checks]
}

resource "genesyscloud_integration_action" "handoff" {
  name           = "CareConnect self-service - request_handoff (${var.deployment_name})"
  category       = "CareConnect self-service"
  integration_id = genesyscloud_integration.handoff.id
  # Not secure: digital bot flows, where the AVA runs, can't call secure data
  # actions. The input carries IDs, a category and the AVA's short note.
  secure          = false
  contract_input  = jsonencode(jsondecode(file("${path.module}/../schemas/request_handoff.input.schema.json")))
  contract_output = jsonencode(jsondecode(file("${path.module}/../schemas/request_handoff.output.schema.json")))

  config_request {
    request_url_template = "${aws_apigatewayv2_api.handoff.api_endpoint}/handoff"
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
