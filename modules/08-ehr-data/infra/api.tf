# ----------------------------------------------------------------- Genesys Cloud -> AWS (web_services transport, default)
#
# This is where Genesys Cloud and AWS meet. Genesys Cloud's Web Services Data
# Actions call an Amazon API Gateway HTTPS endpoint, sending a shared API key
# in a header. The Lambda functions check the key (constant-time compare)
# before running any operation. No cross-account IAM trust is involved.
#
# Routes mirror the Lambda transport's IAM gating: POST /read always, and
# POST /write only when write operations are enabled.
#
# Demo-only: the API key is generated here, so it's in Terraform state (local,
# git-ignored) and in the Genesys Cloud credential. Rotate it with
# `terraform apply -replace=random_password.api_key[0]`.

locals {
  use_web_services = !local.use_lambda_transport
  api_routes       = local.use_web_services ? merge({ read = "read" }, local.writes_enabled ? { write = "write" } : {}) : {}
  api_key_header   = "x-careconnect-key"
}

resource "random_password" "api_key" {
  count   = local.use_web_services ? 1 : 0
  length  = 48
  special = false
}

resource "aws_secretsmanager_secret" "api_key" {
  #checkov:skip=CKV2_AWS_57:Demo-only. Rotate by replacing random_password.api_key, which updates Genesys Cloud too.
  count                   = local.use_web_services ? 1 : 0
  name                    = "careconnect/${var.deployment_name}/08-ehr-api-key"
  description             = "CareConnect ${var.deployment_name}: shared key Genesys Cloud sends to the EHR API."
  kms_key_id              = aws_kms_key.ehr.arn
  recovery_window_in_days = 0 # demo-only: teardown removes it immediately
}

resource "aws_secretsmanager_secret_version" "api_key" {
  count         = local.use_web_services ? 1 : 0
  secret_id     = aws_secretsmanager_secret.api_key[0].id
  secret_string = random_password.api_key[0].result
}

resource "aws_apigatewayv2_api" "ehr" {
  count         = local.use_web_services ? 1 : 0
  name          = "${local.prefix}-ehr"
  description   = "CareConnect ${var.deployment_name} EHR API for Genesys Cloud Web Services Data Actions. Demo only."
  protocol_type = "HTTP"
}

resource "aws_cloudwatch_log_group" "api" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; access logs hold no request bodies.
  count             = local.use_web_services ? 1 : 0
  name              = "/aws/apigateway/${local.prefix}-ehr"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.ehr.arn
}

resource "aws_apigatewayv2_stage" "ehr" {
  count       = local.use_web_services ? 1 : 0
  api_id      = aws_apigatewayv2_api.ehr[0].id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_rate_limit  = var.api_throttle.rate
    throttling_burst_limit = var.api_throttle.burst
  }

  # Access logs record request metadata only: never bodies or the API key header.
  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.api[0].arn
    format = jsonencode({
      requestId = "$context.requestId", route = "$context.routeKey", status = "$context.status",
      latencyMs = "$context.integrationLatency", sourceIp = "$context.identity.sourceIp",
    })
  }
}

resource "aws_apigatewayv2_integration" "fn" {
  for_each               = local.api_routes
  api_id                 = aws_apigatewayv2_api.ehr[0].id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.fn[each.key].invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 10000
}

resource "aws_apigatewayv2_route" "fn" {
  #checkov:skip=CKV_AWS_309:The API key is checked in the function before any operation runs (constant-time compare against Secrets Manager).
  for_each  = local.api_routes
  api_id    = aws_apigatewayv2_api.ehr[0].id
  route_key = "POST /${each.value}"
  target    = "integrations/${aws_apigatewayv2_integration.fn[each.key].id}"
}

resource "aws_lambda_permission" "api" {
  for_each      = local.api_routes
  statement_id  = "AllowApiGateway${title(each.key)}"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.fn[each.key].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.ehr[0].execution_arn}/*/POST/${each.value}"
}
