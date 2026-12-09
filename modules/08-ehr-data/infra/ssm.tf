# Outputs other modules read (for example 01-front-door). Each is also a
# Terraform output, so a dependent module can take them as variables instead.

locals {
  published = {
    integration_id           = genesyscloud_integration.ehr[var.genesys_transport].id
    data_action_ids          = jsonencode({ for op, action in genesyscloud_integration_action.ehr : op => action.id })
    read_function_name       = aws_lambda_function.fn["read"].function_name
    write_function_name      = aws_lambda_function.fn["write"].function_name
    followup_function_name   = aws_lambda_function.fn["followup"].function_name
    followup_function_arn    = aws_lambda_function.fn["followup"].arn
    write_operations_enabled = tostring(local.writes_enabled)
    # Architect flows reference data actions by category and name.
    data_action_category = "CareConnect EHR"
    data_action_names    = jsonencode({ for op, action in genesyscloud_integration_action.ehr : op => action.name })
    # Where records live (dynamodb, healthlake or external_fhir), for docs and checks in other modules.
    ehr_backend = var.ehr_backend
  }
}

resource "aws_ssm_parameter" "published" {
  #checkov:skip=CKV2_AWS_34:These are resource IDs and names, not secrets; SecureString would make every dependent module need KMS access.
  for_each = local.published

  name  = "/careconnect/${var.deployment_name}/${local.module}/${each.key}"
  type  = "String"
  tier  = "Standard"
  value = each.value
}
