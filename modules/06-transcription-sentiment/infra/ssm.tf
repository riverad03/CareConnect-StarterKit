# Outputs other modules read (07 and 09). Each is also a Terraform output.

locals {
  published = {
    transcript_table_name  = aws_dynamodb_table.transcripts.name
    transcript_table_arn   = aws_dynamodb_table.transcripts.arn
    transcript_kms_key_arn = aws_kms_key.transcripts.arn
    insights_bus_name      = aws_cloudwatch_event_bus.insights.name
    insights_bus_arn       = aws_cloudwatch_event_bus.insights.arn
    analyzer_function_name = aws_lambda_function.analyzer.function_name # src/transcripts/try_it.py invokes it
  }
}

resource "aws_ssm_parameter" "published" {
  #checkov:skip=CKV2_AWS_34:These are names and ARNs, not secrets; SecureString would make every reader need KMS access.
  for_each = local.published

  name  = "/careconnect/${var.deployment_name}/${local.module}/${each.key}"
  type  = "String"
  tier  = "Standard"
  value = each.value
}
