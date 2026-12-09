output "function_name" {
  value = aws_lambda_function.followup.function_name
}

output "table_name" {
  description = "Idempotency table (the sandbox test reads it)."
  value       = aws_dynamodb_table.followup.name
}

output "event_source_name" {
  description = "Partner event source Genesys Cloud publishes to."
  value       = local.event_source_name
}

output "acw_rule_name" {
  value = aws_cloudwatch_event_rule.acw.name
}

output "acw_event_pattern" {
  description = "The rule's event pattern (test_rule.py checks it)."
  value       = aws_cloudwatch_event_rule.acw.event_pattern
}

output "dlq_url" {
  value = aws_sqs_queue.dlq.id
}

output "followup_bus_name" {
  value = aws_cloudwatch_event_bus.followup.name
}

output "workbin_id" {
  value = genesyscloud_task_management_workbin.followup.id
}

output "worktype_id" {
  value = genesyscloud_task_management_worktype.care_plan.id
}

output "try_queue_id" {
  description = "Stand-in queue for src/followup/try_it.py (infra/standins.tf), or \"none\" when module 01's wrap-up codes are used."
  value       = local.use_standins ? genesyscloud_routing_queue.standin[0].id : "none"
}

output "wrapup_code_ids" {
  description = "Wrap-up codes that create follow-up work (scenario key -> Genesys ID)."
  value       = { for k in local.active_keys : k => local.wrapup_code_ids[k] if contains(keys(local.wrapup_code_ids), k) }
}
