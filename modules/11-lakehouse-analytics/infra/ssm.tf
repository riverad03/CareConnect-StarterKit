# Outputs the step 8 eval reads. Each is also a Terraform output.
locals {
  published = {
    lake_bucket          = aws_s3_bucket.lake.id
    glue_database        = aws_glue_catalog_database.lake.name
    glue_table           = aws_glue_catalog_table.conversations.name
    athena_workgroup     = aws_athena_workgroup.lake.name
    ingest_function_name = aws_lambda_function.ingest.function_name
    named_query_ids      = jsonencode({ for k, q in aws_athena_named_query.ready_made : k => q.id })
  }
}

resource "aws_ssm_parameter" "published" {
  #checkov:skip=CKV2_AWS_34:Names and IDs, not secrets.
  for_each = local.published
  name     = "/careconnect/${var.deployment_name}/${local.module}/${each.key}"
  type     = "String"
  tier     = "Standard"
  value    = each.value
}
