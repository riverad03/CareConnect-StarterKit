# Outputs other modules (03) and the eval harnesses (E10, E11) read. Each is also a Terraform output.
locals {
  published = {
    agent_runtime_arn    = aws_bedrockagentcore_agent_runtime.agent.agent_runtime_arn
    agent_runtime_id     = aws_bedrockagentcore_agent_runtime.agent.agent_runtime_id
    agent_log_group      = aws_cloudwatch_log_group.agent.name
    bridge_function_name = aws_lambda_function.bridge.function_name
    integration_id       = genesyscloud_integration.pa.id
    check_action_id      = genesyscloud_integration_action.check.id
    check_action_name    = genesyscloud_integration_action.check.name
    data_action_category = local.data_action_category
  }
}

resource "aws_ssm_parameter" "published" {
  #checkov:skip=CKV2_AWS_34:Names, IDs and ARNs, not secrets.
  for_each = local.published
  name     = "/careconnect/${var.deployment_name}/${local.module}/${each.key}"
  type     = "String"
  tier     = "Standard"
  value    = each.value
}
