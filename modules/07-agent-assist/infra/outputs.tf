output "assist_bus_name" {
  description = "Custom bus with AssistSuggested and CallSummarized events (source careconnect.assist). Module 09 subscribes."
  value       = aws_cloudwatch_event_bus.assist.name
}

output "assist_bus_arn" {
  value = aws_cloudwatch_event_bus.assist.arn
}

output "assist_table_name" {
  description = "Suggestions and summaries per call (AI-generated text). Module 09 reads it; the sandbox test checks it."
  value       = aws_dynamodb_table.assist.name
}

output "assist_table_arn" {
  value = aws_dynamodb_table.assist.arn
}

output "assist_kms_key_arn" {
  description = "Key consumers need (kms:Decrypt via DynamoDB) to read the assist table."
  value       = aws_kms_key.assist.arn
}

output "suggest_function_name" {
  value = aws_lambda_function.suggest.function_name
}

output "summarize_function_name" {
  value = aws_lambda_function.summarize.function_name
}

output "knowledge_base_id" {
  value = aws_bedrockagent_knowledge_base.procedures.id
}

output "summary_queue_url" {
  value = aws_sqs_queue.summary.id
}

output "dlq_url" {
  value = aws_sqs_queue.dlq.id
}
