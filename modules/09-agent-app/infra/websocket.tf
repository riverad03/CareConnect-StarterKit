# ----------------------------------------------------------------- the WebSocket API
#
# No authorizer on $connect: browsers can't send a token header on a
# WebSocket, and a token in the URL would be logged. The socket function checks
# the agent's Genesys Cloud token in the first message (subscribe) and sends
# nothing to a connection that hasn't passed.

resource "aws_apigatewayv2_api" "socket" {
  name                       = "${local.prefix}-socket"
  description                = "CareConnect ${var.deployment_name}: live assist feed for the agent app (demo)"
  protocol_type              = "WEBSOCKET"
  route_selection_expression = "$request.body.action"
}

resource "aws_apigatewayv2_integration" "socket" {
  api_id             = aws_apigatewayv2_api.socket.id
  integration_type   = "AWS_PROXY"
  integration_uri    = aws_lambda_function.socket.invoke_arn
  integration_method = "POST"
}

resource "aws_apigatewayv2_route" "routes" {
  #checkov:skip=CKV_AWS_309:The agent's Genesys Cloud token is checked in the subscribe message (see the comment above); browsers can't send it on $connect.
  for_each  = toset(["$connect", "$disconnect", "$default", "subscribe"])
  api_id    = aws_apigatewayv2_api.socket.id
  route_key = each.key
  target    = "integrations/${aws_apigatewayv2_integration.socket.id}"
}

resource "aws_apigatewayv2_stage" "live" {
  #checkov:skip=CKV_AWS_76:Demo-only. API access logs would add a log group; the functions log every connection and subscription with IDs only.
  api_id      = aws_apigatewayv2_api.socket.id
  name        = local.stage_name
  auto_deploy = true

  default_route_settings {
    throttling_rate_limit  = 50
    throttling_burst_limit = 100
  }

  depends_on = [aws_apigatewayv2_route.routes]
}

resource "aws_lambda_permission" "socket_from_api" {
  statement_id  = "AllowWebSocketApi"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.socket.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.socket.execution_arn}/*"
}
