# Module 08 reads case_function_arn when connectors.servicenow.enabled is true.
locals {
  published = {
    case_function_arn  = aws_lambda_function.case.arn
    case_function_name = aws_lambda_function.case.function_name
    secret_arn         = local.secret_arn
  }
}

resource "aws_ssm_parameter" "published" {
  #checkov:skip=CKV2_AWS_34:Names and ARNs, not secrets (the secret's value is in Secrets Manager).
  for_each = local.published
  name     = "/careconnect/${var.deployment_name}/${local.connector}/${each.key}"
  type     = "String"
  tier     = "Standard"
  value    = each.value
}
