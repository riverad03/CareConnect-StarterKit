# Outputs other tools read (the sandbox test). Each is also a Terraform output.
locals {
  published = {
    app_url                = local.app_url
    websocket_url          = local.websocket_url
    oauth_client_id        = genesyscloud_oauth_client.app.id
    socket_function_name   = aws_lambda_function.socket.function_name
    push_function_name     = aws_lambda_function.push.function_name
    connections_table_name = aws_dynamodb_table.connections.name
    # For src/agent_app/try_it.py: where the app's feed comes from (modules 06
    # and 07's buses and tables, or this module's stand-ins, infra/standins.tf),
    # and the queue the app appears on.
    feed_insights_bus_name     = local.insights_bus_name
    feed_assist_bus_name       = local.assist_bus_name
    feed_transcript_table_name = local.transcript_table_name
    feed_assist_table_name     = local.assist_table_name
    widget_queue_id            = local.widget_queue_id
  }
}

resource "aws_ssm_parameter" "published" {
  #checkov:skip=CKV2_AWS_34:These are names, URLs and a public OAuth client ID, not secrets.
  for_each = local.published

  name  = "/careconnect/${var.deployment_name}/${local.module}/${each.key}"
  type  = "String"
  tier  = "Standard"
  value = each.value
}
