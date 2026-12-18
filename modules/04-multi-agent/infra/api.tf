# ----------------------------------------------------------------- Genesys Cloud -> AWS
#
# This is where Genesys Cloud and AWS meet. The AVA's check_prior_authorization
# tool is a Web Services data action that POSTs to this API with a shared key in
# x-careconnect-key (modules 08, 03 and 05 use the same pattern). The bridge
# checks the key before anything else. No cross-account IAM trust.
#
# Demo-only: the key is generated here, so it's in Terraform state (local,
# git-ignored) and in the Genesys Cloud credential. Rotate it with
# `terraform apply -replace=random_password.api_key`.

locals {
  api_key_header = "x-careconnect-key"
}

resource "random_password" "api_key" {
  length  = 48
  special = false
}

resource "aws_secretsmanager_secret" "api_key" {
  #checkov:skip=CKV2_AWS_57:Demo-only. Rotate by replacing random_password.api_key, which updates Genesys Cloud too.
  name                    = "careconnect/${var.deployment_name}/04-pa-api-key"
  description             = "CareConnect ${var.deployment_name}: shared key Genesys Cloud sends to the prior authorization API."
  kms_key_id              = aws_kms_key.agent.arn
  recovery_window_in_days = 0 # demo-only: teardown removes it immediately
}

resource "aws_secretsmanager_secret_version" "api_key" {
  secret_id     = aws_secretsmanager_secret.api_key.id
  secret_string = random_password.api_key.result
}

resource "aws_apigatewayv2_api" "pa" {
  name          = "${local.prefix}-pa"
  description   = "CareConnect ${var.deployment_name}: the AVA's check_prior_authorization tool (Web Services Data Action). Demo only."
  protocol_type = "HTTP"
}

resource "aws_cloudwatch_log_group" "api" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; access logs hold no request bodies.
  name              = "/aws/apigateway/${local.prefix}-pa"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.agent.arn
}

resource "aws_apigatewayv2_stage" "pa" {
  api_id      = aws_apigatewayv2_api.pa.id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_rate_limit  = 10
    throttling_burst_limit = 20
  }

  # Request metadata only: never bodies or the key header.
  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.api.arn
    format = jsonencode({
      requestId = "$context.requestId", route = "$context.routeKey", status = "$context.status",
      latencyMs = "$context.integrationLatency",
    })
  }
}

resource "aws_apigatewayv2_integration" "pa" {
  api_id                 = aws_apigatewayv2_api.pa.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.bridge.invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 25000
}

resource "aws_apigatewayv2_route" "pa" {
  #checkov:skip=CKV_AWS_309:The shared key is checked in the function before anything runs (constant-time compare against Secrets Manager).
  api_id    = aws_apigatewayv2_api.pa.id
  route_key = "POST /prior-auth"
  target    = "integrations/${aws_apigatewayv2_integration.pa.id}"
}

resource "aws_lambda_permission" "api" {
  statement_id  = "AllowApiGatewayPriorAuth"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.bridge.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.pa.execution_arn}/*/POST/prior-auth"
}
# Evidence investigation routes (off by default). The same Lambda and the same shared key check as version 1; a route that
# isn't built into the package answers 404, and so does one whose switch is off.
resource "aws_apigatewayv2_route" "pa_v2" {
  #checkov:skip=CKV_AWS_309:The shared key is checked in the function before anything runs (constant-time compare against Secrets Manager).
  for_each  = var.investigation_enabled ? toset(["/v2/prior-auth", "/v2/prior-auth/result"]) : toset([])
  api_id    = aws_apigatewayv2_api.pa.id
  route_key = "POST ${each.value}"
  target    = "integrations/${aws_apigatewayv2_integration.pa.id}"
}
resource "aws_lambda_permission" "api_v2" {
  for_each      = var.investigation_enabled ? { prior_auth = "/v2/prior-auth", result = "/v2/prior-auth/result" } : {}
  statement_id  = "AllowApiGatewayInvestigation${title(each.key)}"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.bridge.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.pa.execution_arn}/*/POST${each.value}"
}

