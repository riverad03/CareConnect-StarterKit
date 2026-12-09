# Second line of defense for "no patient data in logs": CloudWatch Logs masks
# patient identifiers in the function's log group if one ever slips past the
# logs helper's allowlist. Module 12's published policy is used when it's
# deployed; otherwise this module's copy.

locals {
  data_protection_policy = lookup(
    local.governance,
    "${local.governance_path}/data_protection_policy",
    templatefile("${path.module}/data-protection-policy.json.tftpl", { name = "${local.prefix}-data-protection" }),
  )
}

resource "aws_cloudwatch_log_data_protection_policy" "analyzer" {
  log_group_name  = aws_cloudwatch_log_group.analyzer.name
  policy_document = local.data_protection_policy
}
