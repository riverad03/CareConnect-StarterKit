# Outputs other modules (and the sandbox tests) read. Each is also a Terraform output.

locals {
  published = {
    schedule_group        = aws_scheduler_schedule_group.reminders.name
    reminder_channel      = local.channel
    inbox_url             = coalesce(local.inbox_url, "none")
    planner_function_name = aws_lambda_function.fn["planner"].function_name
    sender_function_name  = aws_lambda_function.fn["sender"].function_name
  }
}

resource "aws_ssm_parameter" "published" {
  #checkov:skip=CKV2_AWS_34:These are names and a URL, not secrets; SecureString would make every reader need KMS access.
  for_each = local.published

  name  = "/careconnect/${var.deployment_name}/${local.module}/${each.key}"
  type  = "String"
  tier  = "Standard"
  value = each.value
}
