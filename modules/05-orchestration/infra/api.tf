# ----------------------------------------------------------------- Genesys Cloud -> AWS
#
# The workflow's run_triage step is a Web Services data action that POSTs to
# this API with a shared key in x-careconnect-key (modules 08 and 03 use the
# same pattern). The entry function checks the key before anything else.
# No cross-account IAM trust.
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
  name                    = "careconnect/${var.deployment_name}/05-triage-api-key"
  description             = "CareConnect ${var.deployment_name}: shared key Genesys Cloud sends to the triage API."
  kms_key_id              = aws_kms_key.triage.arn
  recovery_window_in_days = 0 # demo-only: teardown removes it immediately
}

resource "aws_secretsmanager_secret_version" "api_key" {
  secret_id     = aws_secretsmanager_secret.api_key.id
  secret_string = random_password.api_key.result
}

resource "aws_apigatewayv2_api" "triage" {
  name          = "${local.prefix}-triage"
  description   = "CareConnect ${var.deployment_name}: the triage workflow's run_triage step (Web Services Data Action). Demo only."
  protocol_type = "HTTP"
}

resource "aws_cloudwatch_log_group" "api" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; access logs hold no request bodies.
  name              = "/aws/apigateway/${local.prefix}-triage"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.triage.arn
}

resource "aws_apigatewayv2_stage" "triage" {
  api_id      = aws_apigatewayv2_api.triage.id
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

resource "aws_apigatewayv2_integration" "triage" {
  api_id                 = aws_apigatewayv2_api.triage.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.entry.invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 29000 # the state machine runs inside this request
}

resource "aws_apigatewayv2_route" "triage" {
  #checkov:skip=CKV_AWS_309:The shared key is checked in the function before anything runs (constant-time compare against Secrets Manager).
  api_id    = aws_apigatewayv2_api.triage.id
  route_key = "POST /triage"
  target    = "integrations/${aws_apigatewayv2_integration.triage.id}"
}

resource "aws_lambda_permission" "api" {
  statement_id  = "AllowApiGatewayTriage"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.entry.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.triage.execution_arn}/*/POST/triage"
}
