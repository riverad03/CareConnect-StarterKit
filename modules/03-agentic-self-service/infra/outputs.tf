output "bot_flow_name" {
  description = "Digital bot flow module 01 calls after verification."
  value       = local.bot_flow_name
}

output "ava_id" {
  value = genesyscloud_agentic_virtual_agent.patient.id
}

output "ava_name" {
  value = genesyscloud_agentic_virtual_agent.patient.name
}

output "ava_version" {
  description = "The ProductionReady version flows use."
  value       = genesyscloud_agentic_virtual_agent_version.patient.version
}

output "handoff_action_name" {
  value = genesyscloud_integration_action.handoff.name
}

output "handoff_function_name" {
  value = aws_lambda_function.handoff.function_name
}

output "handoff_api_endpoint" {
  value = "${aws_apigatewayv2_api.handoff.api_endpoint}/handoff"
}
