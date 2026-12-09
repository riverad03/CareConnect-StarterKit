# ----------------------------------------------------------------- the run_triage data action
#
# A Web Services Data Actions integration with a User Defined credential
# holding the shared key, and one action: run_triage. Its contract comes
# straight from ../schemas, so the function and Genesys Cloud always agree.
# This is where Genesys Cloud and AWS meet: the workflow's data action calls
# API Gateway with the conversation ID, and the entry function starts triage.

locals {
  data_action_category = "CareConnect triage"
  run_triage_name      = "CareConnect triage - run_triage (${var.deployment_name})"
}

resource "genesyscloud_integration_credential" "triage" {
  name                 = "${local.prefix}-triage-api-key"
  credential_type_name = "userDefined"
  fields               = { apiKey = random_password.api_key.result }
}

resource "genesyscloud_integration" "triage" {
  intended_state   = "ENABLED"
  integration_type = "custom-rest-actions"

  config {
    name        = "CareConnect triage (${var.deployment_name})"
    properties  = jsonencode({})
    advanced    = jsonencode({})
    credentials = { basicAuth = genesyscloud_integration_credential.triage.id }
    notes       = "CareConnect 05-orchestration: the triage workflow's run_triage step. Demo only."
  }

  depends_on = [aws_apigatewayv2_stage.triage, aws_lambda_permission.api, terraform_data.checks]
}

resource "genesyscloud_integration_action" "run_triage" {
  name           = local.run_triage_name
  category       = local.data_action_category
  integration_id = genesyscloud_integration.triage.id
  # The input is a conversation ID only; nothing secret flows through the workflow.
  secure          = false
  contract_input  = jsonencode(jsondecode(file("${path.module}/../schemas/run_triage.input.schema.json")))
  contract_output = jsonencode(jsondecode(file("${path.module}/../schemas/run_triage.output.schema.json")))

  config_request {
    request_url_template = "${aws_apigatewayv2_api.triage.api_endpoint}/triage"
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
