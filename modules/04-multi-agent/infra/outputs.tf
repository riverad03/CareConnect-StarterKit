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
