# Outputs the eval harness reads. Each is also a Terraform output.
locals {
  published = {
    workflow_id            = genesyscloud_flow.workflow.id
    trigger_id             = genesyscloud_processautomation_trigger.triage.id
    run_triage_action_name = genesyscloud_integration_action.run_triage.name
    entry_function_name    = aws_lambda_function.entry.function_name
    steps_function_name    = aws_lambda_function.steps.function_name
    state_machine_arn      = aws_sfn_state_machine.triage.arn
    table_name             = aws_dynamodb_table.triage.name
    nurse_queue_id         = local.nurse_queue_id
  }
}

resource "aws_ssm_parameter" "published" {
  #checkov:skip=CKV2_AWS_34:Names, IDs and ARNs, not secrets.
  for_each = local.published

  name  = "/careconnect/${var.deployment_name}/${local.module}/${each.key}"
  type  = "String"
  tier  = "Standard"
  value = each.value
}
