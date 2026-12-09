# Second line of defense for "no patient data in logs": CloudWatch Logs masks
# patient identifiers if one ever slips past the logs helper's allowlist.
# Module 12's published policy is used when it's deployed; otherwise this module's copy.
locals {
  data_protection_policy = lookup(
    local.gov, "data_protection_policy",
    templatefile("${path.module}/data-protection-policy.json.tftpl", { name = "${local.prefix}-data-protection" }),
  )
  protected_log_groups = {
    agent  = aws_cloudwatch_log_group.agent.name
    bridge = aws_cloudwatch_log_group.bridge.name
    api    = aws_cloudwatch_log_group.api.name
  }
}

resource "aws_cloudwatch_log_data_protection_policy" "agent" {
  for_each        = local.protected_log_groups
  log_group_name  = each.value
  policy_document = local.data_protection_policy
}
