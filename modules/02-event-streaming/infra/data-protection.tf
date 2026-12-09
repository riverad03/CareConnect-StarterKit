# Second line of defense for "no patient data in logs": CloudWatch Logs masks
# patient identifiers in this module's log group if one ever slips past the
# logs helper's allowlist. Module 12's published policy is used when it's
# deployed (findings are reported centrally); otherwise this module's copy.

locals {
  data_protection_policy = lookup(
    local.governance,
    "${local.governance_path}/data_protection_policy",
    templatefile("${path.module}/data-protection-policy.json.tftpl", { name = "${local.prefix}-data-protection" }),
  )
}

resource "aws_cloudwatch_log_data_protection_policy" "followup" {
  log_group_name  = aws_cloudwatch_log_group.followup.name
  policy_document = local.data_protection_policy
}
