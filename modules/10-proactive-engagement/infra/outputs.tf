output "schedule_group" {
  description = "EventBridge Scheduler group holding pending reminders."
  value       = aws_scheduler_schedule_group.reminders.name
}

output "reminder_channel" {
  value = local.channel
}

output "inbox_url" {
  description = "Demo inbox page (open messaging only). The key is in Secrets Manager: see the README."
  value       = local.inbox_url
}

output "inbox_key_secret_name" {
  description = "Secrets Manager secret holding the demo inbox page key (open messaging only)."
  value       = try(aws_secretsmanager_secret.inbox_key[0].name, null)
}

output "planner_function_name" {
  value = aws_lambda_function.fn["planner"].function_name
}

output "sender_function_name" {
  value = aws_lambda_function.fn["sender"].function_name
}

output "table_name" {
  description = "Idempotency and inbox table (the sandbox test reads send claims)."
  value       = aws_dynamodb_table.reminders.name
}

output "followup_bus_name" {
  description = "Module 02's bus this module listens to (the sandbox test replays an event on it)."
  value       = local.followup_bus_name
}

output "dlq_url" {
  value = aws_sqs_queue.dlq.id
}

output "voice_campaign_id" {
  value = try(genesyscloud_outbound_campaign.reminders[0].id, null)
}

output "open_messaging_integration_id" {
  value = try(genesyscloud_conversations_messaging_integrations_open.inbox[0].id, null)
}
