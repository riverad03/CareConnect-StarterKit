# Second line of defense for "no patient data in logs": CloudWatch Logs masks
# patient identifiers in this module's log groups if one ever slips past the
# logs helper's allowlist.
#
# When module 12 (governance) is deployed, its published policy is used, so
# findings are reported centrally. Otherwise this module's own copy applies:
# same identifiers, masking still on, findings not delivered anywhere.

locals {
  governance_path = "/careconnect/${var.deployment_name}/12-governance"
}

data "aws_ssm_parameters_by_path" "governance" {
  path = local.governance_path
}

locals {
  governance_params = zipmap(
    data.aws_ssm_parameters_by_path.governance.names,
    data.aws_ssm_parameters_by_path.governance.values,
  )
  data_protection_policy = lookup(
    local.governance_params,
    "${local.governance_path}/data_protection_policy",
    templatefile("${path.module}/data-protection-policy.json.tftpl", { name = "${local.prefix}-data-protection" }),
  )
}

resource "aws_cloudwatch_log_data_protection_policy" "fn" {
  for_each        = aws_cloudwatch_log_group.fn
  log_group_name  = each.value.name
  policy_document = local.data_protection_policy
}

resource "aws_cloudwatch_log_data_protection_policy" "api" {
  count           = length(aws_cloudwatch_log_group.api)
  log_group_name  = aws_cloudwatch_log_group.api[0].name
  policy_document = local.data_protection_policy
}
