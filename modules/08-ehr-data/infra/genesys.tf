# ----------------------------------------------------------------- Genesys Cloud side
#
# An integration, a credential, and one data action per EHR operation.
# Contracts come straight from ../schemas so the Lambda functions and
# Genesys Cloud always agree.
#
#   web_services (default): Web Services Data Actions integration with a User
#     Defined credential holding the API key; actions POST to API Gateway.
#   lambda: AWS Lambda Data Actions integration with the IAM role ARN;
#     actions invoke the functions directly.

locals {
  genesys = local.use_lambda_transport ? {
    integration_type = "aws-lambda-data-actions"
    credential_type  = "amazonWebServicesARN"
    credential_key   = "AmazonWebServicesARN"
    } : {
    integration_type = "custom-rest-actions"
    credential_type  = "userDefined"
    # Web Services Data Actions take their one credential under "basicAuth",
    # whatever the credential's own type is.
    credential_key = "basicAuth"
  }

  credential_fields = local.use_lambda_transport ? { ARN = aws_iam_role.genesys_invoke[0].arn } : { apiKey = random_password.api_key[0].result }

  # Where each operation's data action sends its request.
  target = {
    read  = local.use_lambda_transport ? aws_lambda_function.fn["read"].arn : "${try(aws_apigatewayv2_api.ehr[0].api_endpoint, "")}/read"
    write = local.use_lambda_transport ? aws_lambda_function.fn["write"].arn : "${try(aws_apigatewayv2_api.ehr[0].api_endpoint, "")}/write"
  }

  data_actions = merge(
    { for op in local.read_operations : op => local.target.read },
    local.writes_enabled ? { for op in local.write_operations : op => local.target.write } : {},
  )
}

# Genesys Cloud can't change a credential's or integration's type in place,
# so both are keyed by transport: switching transport creates new ones.
resource "genesyscloud_integration_credential" "ehr" {
  for_each             = toset([var.genesys_transport])
  name                 = "${local.prefix}-ehr-${local.use_lambda_transport ? "lambda-role" : "api-key"}"
  credential_type_name = local.genesys.credential_type
  fields               = local.credential_fields
}

resource "genesyscloud_integration" "ehr" {
  for_each         = toset([var.genesys_transport])
  intended_state   = "ENABLED"
  integration_type = local.genesys.integration_type

  config {
    name        = "CareConnect EHR (${var.deployment_name})"
    properties  = jsonencode({})
    advanced    = jsonencode({})
    credentials = { (local.genesys.credential_key) = genesyscloud_integration_credential.ehr[each.key].id }
    notes       = "CareConnect 08-ehr-data: synthetic EHR on AWS (${var.genesys_transport} transport). Demo only."
  }

  depends_on = [aws_iam_role_policy.genesys_invoke, aws_apigatewayv2_stage.ehr, aws_lambda_permission.api]
}

resource "genesyscloud_integration_action" "ehr" {
  for_each = local.data_actions

  name           = "CareConnect EHR - ${each.key} (${var.deployment_name})"
  category       = "CareConnect EHR"
  integration_id = genesyscloud_integration.ehr[var.genesys_transport].id
  # Secure data actions keep inputs and outputs out of flow execution data, but
  # web messaging flows can't call them. Reads follow var.secure_read_actions;
  # writes follow var.ehr_secure_write_actions (secure by default; module 03's
  # AVA, in a digital bot flow, needs them non-secure).
  secure = contains(local.write_operations, each.key) ? var.ehr_secure_write_actions : var.secure_read_actions

  contract_input  = jsonencode(jsondecode(file("${path.module}/../schemas/${each.key}.input.schema.json")))
  contract_output = jsonencode(jsondecode(file("${path.module}/../schemas/${each.key}.output.schema.json")))

  config_request {
    request_url_template = each.value
    request_type         = "POST"
    # Same body on both transports: the operation name plus the action input.
    request_template = "{\"operation\": \"${each.key}\", \"input\": $${input.rawRequest}}"
    headers = local.use_lambda_transport ? {} : {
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
