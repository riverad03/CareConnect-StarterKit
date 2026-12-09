# Outputs other modules and the eval harnesses read (module 09, E9, E10). Each is also a Terraform output.
locals {
  published = {
    assist_bus_name         = aws_cloudwatch_event_bus.assist.name
    assist_bus_arn          = aws_cloudwatch_event_bus.assist.arn
    assist_table_name       = aws_dynamodb_table.assist.name
    assist_table_arn        = aws_dynamodb_table.assist.arn
    assist_kms_key_arn      = aws_kms_key.assist.arn
    suggest_function_name   = aws_lambda_function.suggest.function_name
    summarize_function_name = aws_lambda_function.summarize.function_name
    knowledge_base_id       = aws_bedrockagent_knowledge_base.procedures.id
  }
}

resource "aws_ssm_parameter" "published" {
  #checkov:skip=CKV2_AWS_34:These are names, IDs and ARNs, not secrets; SecureString would make every reader need KMS access.
  for_each = local.published

  name  = "/careconnect/${var.deployment_name}/${local.module}/${each.key}"
  type  = "String"
  tier  = "Standard"
  value = each.value
}
