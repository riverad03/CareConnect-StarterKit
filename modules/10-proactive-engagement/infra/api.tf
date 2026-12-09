# Open messaging only: an HTTPS endpoint for Genesys Cloud's webhook and the demo inbox page.
#
#   POST /webhook          authenticated by the X-Hub-Signature-256 HMAC (checked in the function)
#   GET  /inbox            static page, no data
#   GET  /inbox/messages   authenticated by the x-careconnect-key header (checked in the function)
#
# Public Lambda function URLs are blocked in some accounts, so this is API Gateway.

resource "aws_apigatewayv2_api" "inbox" {
  count         = local.use_open_messaging ? 1 : 0
  name          = "${local.prefix}-inbox"
  protocol_type = "HTTP"
  description   = "CareConnect open messaging webhook and demo inbox"
}

resource "aws_cloudwatch_log_group" "api" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; access logs hold request IDs and status codes only.
  count             = local.use_open_messaging ? 1 : 0
  name              = "/aws/apigateway/${local.prefix}-inbox"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.reminders.arn
}

resource "aws_apigatewayv2_stage" "inbox" {
  count       = local.use_open_messaging ? 1 : 0
  api_id      = aws_apigatewayv2_api.inbox[0].id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_rate_limit  = 10
    throttling_burst_limit = 20
  }

  # No query strings, headers or bodies in access logs.
  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.api[0].arn
    format = jsonencode({
      requestId   = "$context.requestId", routeKey = "$context.routeKey", status = "$context.status",
      requestTime = "$context.requestTime", integrationStatus = "$context.integrationStatus",
    })
  }
}

resource "aws_apigatewayv2_integration" "inbox" {
  count                  = local.use_open_messaging ? 1 : 0
  api_id                 = aws_apigatewayv2_api.inbox[0].id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.inbox[0].invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "inbox" {
  #checkov:skip=CKV_AWS_309:Authenticated in the function: Genesys Cloud's HMAC signature on POST /webhook, the inbox key header on /inbox/messages.
  for_each  = local.use_open_messaging ? toset(["POST /webhook", "GET /inbox", "GET /inbox/messages"]) : toset([])
  api_id    = aws_apigatewayv2_api.inbox[0].id
  route_key = each.value
  target    = "integrations/${aws_apigatewayv2_integration.inbox[0].id}"
}

resource "aws_lambda_permission" "inbox_from_api" {
  count         = local.use_open_messaging ? 1 : 0
  statement_id  = "AllowApiGateway"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.inbox[0].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.inbox[0].execution_arn}/*/*"
}

locals {
  inbox_url = try("${aws_apigatewayv2_api.inbox[0].api_endpoint}/inbox", null)
}
