output "agent_runtime_arn" {
  description = "The prior authorization agent (AgentCore Runtime, A2A, IAM auth)."
  value       = aws_bedrockagentcore_agent_runtime.agent.agent_runtime_arn
}

output "agent_runtime_id" {
  value = aws_bedrockagentcore_agent_runtime.agent.agent_runtime_id
}

output "agent_log_group" {
  value = aws_cloudwatch_log_group.agent.name
}

output "bridge_function_name" {
  description = "The A2A client behind the data action. Also the E10 entry point (direct invocation)."
  value       = aws_lambda_function.bridge.function_name
}

output "integration_id" {
  value = genesyscloud_integration.pa.id
}

output "check_action_id" {
  value = genesyscloud_integration_action.check.id
}

output "check_action_name" {
  value = genesyscloud_integration_action.check.name
}

output "data_action_category" {
  value = local.data_action_category
}

output "prior_auth_api_endpoint" {
  value = "${aws_apigatewayv2_api.pa.api_endpoint}/prior-auth"
}
output "check_v2_action_id" {
  description = "The version 2 check action (evidence investigation), or - when it is off."
  value       = var.investigation_enabled ? genesyscloud_integration_action.investigation["check_v2"].id : "-"
}
output "check_v2_action_name" {
  value = var.investigation_enabled ? genesyscloud_integration_action.investigation["check_v2"].name : "-"
}
output "result_action_id" {
  description = "The re-entry action (get_investigation_result), or - when it is off."
  value       = var.investigation_enabled ? genesyscloud_integration_action.investigation["result"].id : "-"
}
output "result_action_name" {
  value = var.investigation_enabled ? genesyscloud_integration_action.investigation["result"].name : "-"
}
output "review_api_url" {
  description = "The evidence review API (reviewers call it with a Genesys Cloud access token), or - when the investigation is off."
  value       = var.investigation_enabled ? aws_apigatewayv2_api.reviews[0].api_endpoint : "-"
}
output "investigation_state_machine_arn" {
  description = "The investigation workflow (Step Functions Standard), or - when the investigation is off."
  value       = var.investigation_enabled ? aws_sfn_state_machine.investigation[0].arn : "-"
}
output "investigator_runtime_arn" {
  description = "The investigator's AgentCore Runtime, or - when the investigation is off."
  value       = var.investigation_enabled ? aws_bedrockagentcore_agent_runtime.investigator[0].agent_runtime_arn : "-"
}
output "investigation_dead_letter_queue_url" {
  description = "Where steps that couldn't finish are recorded (task IDs and reason codes only), or - when the investigation is off."
  value       = var.investigation_enabled ? aws_sqs_queue.investigation_dlq[0].url : "-"
}
output "investigation_red_team_function_name" {
  description = "The E10 entry point for the evidence investigation, or - unless the investigation and ai.red_team_entry_points are both on."
  value       = local.red_team ? aws_lambda_function.investigation["redteam"].function_name : "-"
}
output "investigation_bucket" {
  description = "The evidence investigation's documents and protected records (S3), or - when the investigation is off. Used by the document loader."
  value       = var.investigation_enabled ? aws_s3_bucket.investigation[0].id : "-"
}
output "investigation_table" {
  description = "The evidence investigation's tasks, reviews and passage index (DynamoDB), or - when the investigation is off. Used by the document loader."
  value       = var.investigation_enabled ? aws_dynamodb_table.investigation[0].name : "-"
}
output "escalation_workbin_id" {
  description = "The workbin an unknown result's workitem is created in, or - when the investigation is off."
  value       = var.investigation_enabled ? genesyscloud_task_management_workbin.escalation[0].id : "-"
}
output "escalation_worktype_id" {
  description = "The worktype of that workitem, or - when the investigation is off."
  value       = var.investigation_enabled ? genesyscloud_task_management_worktype.escalation[0].id : "-"
}
output "review_panel_url" {
  description = "The review panel (Interaction Widget app) in the Genesys Cloud workspace, or - when the investigation is off."
  value       = var.investigation_enabled ? local.panel_url : "-"
}
output "review_panel_group_id" {
  description = "The Genesys Cloud group whose members see the panel next to a chat in the prior authorization queue, or - when the investigation is off."
  value       = var.investigation_enabled ? genesyscloud_group.panel[0].id : "-"
}
output "review_panel_client_id" {
  description = "The panel's sign-in OAuth client (Authorization Code with PKCE, no secret), or - when the investigation is off."
  value       = var.investigation_enabled ? genesyscloud_oauth_client.panel[0].id : "-"
}
output "reviewer_role_id" {
  description = "The reviewer role Terraform manages, or - when the investigation is off or investigation.manage_reviewer_role is false."
  value       = local.manage_reviewer_role ? genesyscloud_auth_role.reviewer[0].id : "-"
}
