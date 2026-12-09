# Second line of defense for "no patient data in logs": CloudWatch Logs masks
# patient identifiers if one ever slips past the logs helper's allowlist.
# Module 12's published policy is used when it's deployed; otherwise this module's copy.
locals {
  data_protection_policy = lookup(
    local.outputs_of["12-governance"], "data_protection_policy",
    templatefile("${path.module}/data-protection-policy.json.tftpl", { name = "${local.prefix}-data-protection" }),
  )
}

resource "aws_cloudwatch_log_data_protection_policy" "handoff" {
  log_group_name  = aws_cloudwatch_log_group.handoff.name
  policy_document = local.data_protection_policy
}
resource "aws_cloudwatch_log_data_protection_policy" "api" {
  log_group_name  = aws_cloudwatch_log_group.api.name
  policy_document = local.data_protection_policy
}
