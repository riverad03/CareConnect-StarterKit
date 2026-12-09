output "function_name" {
  value = aws_lambda_function.analyzer.function_name
}

output "transcript_table_name" {
  description = "Utterances and insights per call (modules 07 and 09 read it; the sandbox test checks it)."
  value       = aws_dynamodb_table.transcripts.name
}

output "transcript_table_arn" {
  value = aws_dynamodb_table.transcripts.arn
}

output "transcript_kms_key_arn" {
  description = "Key consumers need (kms:Decrypt via DynamoDB) to read the transcript table."
  value       = aws_kms_key.transcripts.arn
}

output "insights_bus_name" {
  description = "Custom bus with UtteranceAnalyzed and CallEnded events (source careconnect.transcripts)."
  value       = aws_cloudwatch_event_bus.insights.name
}

output "insights_bus_arn" {
  value = aws_cloudwatch_event_bus.insights.arn
}

output "event_source_name" {
  description = "Partner event source Genesys Cloud publishes transcription events to."
  value       = local.event_source_name
}

output "dlq_url" {
  value = aws_sqs_queue.dlq.id
}
