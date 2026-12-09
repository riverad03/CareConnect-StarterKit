output "lake_bucket" {
  value = aws_s3_bucket.lake.id
}

output "glue_database" {
  value = aws_glue_catalog_database.lake.name
}

output "glue_table" {
  value = aws_glue_catalog_table.conversations.name
}

output "athena_workgroup" {
  description = "Run the ready-made queries in this workgroup (Athena console > Saved queries)."
  value       = aws_athena_workgroup.lake.name
}

output "ingest_function_name" {
  description = "Invoke with {\"start\": \"<ISO time>\", \"end\": \"<ISO time>\"} to ingest a given window."
  value       = aws_lambda_function.ingest.function_name
}

output "named_query_ids" {
  value = { for k, q in aws_athena_named_query.ready_made : k => q.id }
}
