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
    # "-" when the evidence investigation is off (an SSM parameter can't be empty); module 03 reads these when it switches its AVA.
    check_v2_action_id   = var.investigation_enabled ? genesyscloud_integration_action.investigation["check_v2"].id : "-"
    check_v2_action_name = var.investigation_enabled ? genesyscloud_integration_action.investigation["check_v2"].name : "-"
    result_action_id     = var.investigation_enabled ? genesyscloud_integration_action.investigation["result"].id : "-"
    result_action_name   = var.investigation_enabled ? genesyscloud_integration_action.investigation["result"].name : "-"
    # The reviewer-facing API and the workflow, "-" while the investigation is off.
    review_api_url                  = var.investigation_enabled ? aws_apigatewayv2_api.reviews[0].api_endpoint : "-"
    investigation_state_machine_arn = var.investigation_enabled ? aws_sfn_state_machine.investigation[0].arn : "-"
    investigator_runtime_arn        = var.investigation_enabled ? aws_bedrockagentcore_agent_runtime.investigator[0].agent_runtime_arn : "-"
    # The review panel (investigation_panel.tf): its address, the group that sees it and the sign-in client. "-" while the investigation is off.
    review_panel_url       = var.investigation_enabled ? local.panel_url : "-"
    review_panel_group_id  = var.investigation_enabled ? genesyscloud_group.panel[0].id : "-"
    review_panel_client_id = var.investigation_enabled ? genesyscloud_oauth_client.panel[0].id : "-"
    # The reviewer role Terraform manages (investigation_roles.tf); "-" while the investigation is off or investigation.manage_reviewer_role is false.
    reviewer_role_id = local.manage_reviewer_role ? genesyscloud_auth_role.reviewer[0].id : "-"
    # Where an unknown result's workitem is created (investigation_escalation.tf).
    escalation_workbin_id  = var.investigation_enabled ? genesyscloud_task_management_workbin.escalation[0].id : "-"
    escalation_worktype_id = var.investigation_enabled ? genesyscloud_task_management_worktype.escalation[0].id : "-"
    # The E10 entry point; "-" unless the investigation and ai.red_team_entry_points are both on. scripts/release/e10_redteam.py reports "-" as not run.
    investigation_red_team_function_name = local.red_team ? aws_lambda_function.investigation["redteam"].function_name : "-"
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
