output "genesys_secret_name" {
  description = "Set its value with: PYTHONPATH=src python3 -m governance.set_secret --secret-name <this> --from-env"
  value       = aws_secretsmanager_secret.genesys_oauth.name
}

output "genesys_secret_arn" {
  value = aws_secretsmanager_secret.genesys_oauth.arn
}

output "kms_key_arn" {
  value = aws_kms_key.governance.arn
}

output "findings_log_group" {
  value = aws_cloudwatch_log_group.findings.name
}

output "canary_log_group" {
  value = aws_cloudwatch_log_group.canary.name
}

output "trail_created" {
  value = var.governance_create_trail
}

output "budget_created" {
  value = var.governance_budget_email != null
}

output "guardrail_id" {
  value = aws_bedrock_guardrail.phi.guardrail_id
}

output "guardrail_arn" {
  value = aws_bedrock_guardrail.phi.guardrail_arn
}

output "eval_guardrail_id" {
  description = "Guardrail for the release harnesses' judge model only (identifier masking, no denied topics)."
  value       = aws_bedrock_guardrail.eval.guardrail_id
}

output "eval_guardrail_version" {
  value = aws_bedrock_guardrail_version.eval.version
}

output "guardrail_version" {
  description = "Published guardrail version every governed call uses."
  value       = local.phi_guardrail_version
}

output "ai_audit_log_group" {
  value = aws_cloudwatch_log_group.ai_actions.name
}

output "ai_audit_log_group_arn" {
  value = aws_cloudwatch_log_group.ai_actions.arn
}

output "ai_model_id" {
  value = var.ai_model_id
}

output "ai_label" {
  value = var.ai_label
}

output "harness_system_prompt" {
  value = var.harness_system_prompt
}
output "evidence_guardrail_id" {
  description = "The evidence guardrail (the PHI guardrail minus governed_ai.evidence_excluded_topics), for document-reading calls that never reach a patient."
  value       = aws_bedrock_guardrail.evidence.guardrail_id
}
output "evidence_guardrail_arn" {
  value = aws_bedrock_guardrail.evidence.guardrail_arn
}
output "evidence_guardrail_version" {
  value = aws_bedrock_guardrail_version.evidence.version
}
