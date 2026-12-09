output "workflow_id" {
  description = "The Architect workflow the trigger starts."
  value       = genesyscloud_flow.workflow.id
}

output "trigger_id" {
  value = genesyscloud_processautomation_trigger.triage.id
}

output "run_triage_action_name" {
  value = genesyscloud_integration_action.run_triage.name
}

output "entry_function_name" {
  value = aws_lambda_function.entry.function_name
}

output "steps_function_name" {
  description = "Also the E10 entry point (triage_summary)."
  value       = aws_lambda_function.steps.function_name
}

output "state_machine_arn" {
  value = aws_sfn_state_machine.triage.arn
}

output "table_name" {
  value = aws_dynamodb_table.triage.name
}

output "nurse_queue_id" {
  description = "The queue whose conversations get triaged: nurse_queue_id, module 01's, or the stand-in (infra/standins.tf)."
  value       = local.nurse_queue_id
}

output "triage_api_endpoint" {
  value = "${aws_apigatewayv2_api.triage.api_endpoint}/triage"
}
