output "table_name" {
  description = "DynamoDB table holding the synthetic EHR (used by the loader)."
  value       = aws_dynamodb_table.ehr.name
}

output "ehr_config" {
  description = "The EHR configuration passed to the functions (used by the loader)."
  value       = local.ehr_config
}

output "integration_id" {
  description = "Genesys Cloud AWS Lambda data actions integration ID."
  value       = genesyscloud_integration.ehr[var.genesys_transport].id
}

output "data_action_ids" {
  description = "Genesys Cloud data action ID per EHR operation."
  value       = { for op, action in genesyscloud_integration_action.ehr : op => action.id }
}

output "data_action_names" {
  description = "Genesys Cloud data action name per EHR operation (Architect references actions by name)."
  value       = { for op, action in genesyscloud_integration_action.ehr : op => action.name }
}

output "genesys_transport" {
  value = var.genesys_transport
}

output "api_endpoint" {
  description = "HTTPS endpoint Genesys Cloud calls (web_services transport only)."
  value       = try(aws_apigatewayv2_api.ehr[0].api_endpoint, null)
}

output "read_function_name" {
  value = aws_lambda_function.fn["read"].function_name
}

output "write_function_name" {
  value = aws_lambda_function.fn["write"].function_name
}

output "followup_function_name" {
  description = "Follow-up grant function (module 10 invokes it directly; not reachable from Genesys Cloud)."
  value       = aws_lambda_function.fn["followup"].function_name
}

output "followup_function_arn" {
  description = "ARN of the follow-up grant function, for lambda:InvokeFunction in module 10's roles."
  value       = aws_lambda_function.fn["followup"].arn
}

output "write_operations_enabled" {
  value = local.writes_enabled
}

output "ehr_backend" {
  description = "Where clinical records live: dynamodb, healthlake or external_fhir (used by the loader)."
  value       = var.ehr_backend
}

output "fhir_base_url" {
  description = "FHIR R4 base URL for the healthlake and external_fhir backends, else null (used by the loader)."
  value       = local.fhir_base_url
}

output "fhir_id_prefix" {
  description = "ID prefix for this deployment's records on a shared external server, else empty (used by the loader)."
  value       = local.fhir_id_prefix
}

output "healthlake_datastore_id" {
  description = "HealthLake data store ID (healthlake backend only)."
  value       = try(awscc_healthlake_fhir_datastore.ehr[0].datastore_id, null)
}
