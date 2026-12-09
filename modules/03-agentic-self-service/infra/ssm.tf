# Outputs module 01 and the eval harness read. Each is also a Terraform output.
locals {
  published = {
    bot_flow_name         = local.bot_flow_name
    ava_id                = genesyscloud_agentic_virtual_agent.patient.id
    ava_name              = genesyscloud_agentic_virtual_agent.patient.name
    handoff_action_name   = genesyscloud_integration_action.handoff.name
    handoff_function_name = aws_lambda_function.handoff.function_name
    self_service_intents  = jsonencode(concat(var.self_service.intents, local.delegated_intents))
    handoff_routes        = jsonencode(var.self_service.handoff_routes)
  }
}

resource "aws_ssm_parameter" "published" {
  #checkov:skip=CKV2_AWS_34:Names, IDs and routing keys, not secrets.
  for_each = local.published

  name  = "/careconnect/${var.deployment_name}/${local.module}/${each.key}"
  type  = "String"
  tier  = "Standard"
  value = each.value

  # Module 01 reads bot_flow_name to call this flow, so it must be published first.
  depends_on = [genesyscloud_flow.bot]
}
