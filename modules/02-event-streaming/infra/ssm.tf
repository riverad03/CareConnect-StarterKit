# Outputs later modules read (module 10 subscribes to the follow-up bus).
# Each is also a Terraform output.

locals {
  published = {
    followup_bus_name = aws_cloudwatch_event_bus.followup.name
    followup_bus_arn  = aws_cloudwatch_event_bus.followup.arn
    workbin_id        = genesyscloud_task_management_workbin.followup.id
    worktype_id       = genesyscloud_task_management_worktype.care_plan.id
    kms_key_arn       = aws_kms_key.followup.arn
    # For src/followup/try_it.py: the function it invokes, and the stand-in
    # queue ("none" when module 01's codes are used; SSM values can't be empty).
    followup_function_name = aws_lambda_function.followup.function_name
    try_queue_id           = local.use_standins ? genesyscloud_routing_queue.standin[0].id : "none"
  }
}

resource "aws_ssm_parameter" "published" {
  #checkov:skip=CKV2_AWS_34:Resource IDs and names, not secrets; SecureString would make every dependent module need KMS access.
  for_each = local.published

  name  = "/careconnect/${var.deployment_name}/${local.module}/${each.key}"
  type  = "String"
  tier  = "Standard"
  value = each.value
}
