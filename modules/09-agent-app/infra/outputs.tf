output "app_url" {
  description = "The agent app (opened by the Interaction Widget next to each call)."
  value       = local.app_url
}

output "websocket_url" {
  value = local.websocket_url
}

output "oauth_client_id" {
  description = "Public client ID the app signs agents in with (PKCE; no secret)."
  value       = genesyscloud_oauth_client.app.id
}

output "socket_function_name" {
  value = aws_lambda_function.socket.function_name
}

output "push_function_name" {
  value = aws_lambda_function.push.function_name
}

output "connections_table_name" {
  value = aws_dynamodb_table.connections.name
}

output "feed_insights_bus_name" {
  description = "Bus the app's transcript events come from: module 06's insights bus or the stand-in (infra/standins.tf)."
  value       = local.insights_bus_name
}

output "feed_assist_bus_name" {
  description = "Bus the app's assist events come from: module 07's assist bus or the stand-in."
  value       = local.assist_bus_name
}

output "feed_transcript_table_name" {
  description = "Table the app reads transcript text from: module 06's or the stand-in."
  value       = local.transcript_table_name
}

output "feed_assist_table_name" {
  description = "Table the app reads suggestions and summaries from: module 07's or the stand-in."
  value       = local.assist_table_name
}

output "widget_queue_id" {
  description = "Queue whose interactions show the app: widget_queue_id, module 01's, or the stand-in."
  value       = local.widget_queue_id
}

output "widget_group_id" {
  description = "Genesys Cloud group whose members see the app. Add more agents here."
  value       = genesyscloud_group.app.id
}

output "dlq_url" {
  value = aws_sqs_queue.dlq.id
}
