# ----------------------------------------------------------------- AI action audit (AWS side)
#
# The shared bedrock helper writes one record per governed model call here:
# who, why, which model and guardrail, what the guardrail did, outcome and
# timing (schemas/ai_action.schema.json). Never prompt or response text.
# AI modules get logs:CreateLogStream and logs:PutLogEvents on this group only.
#
# Bedrock model invocation logging stays off: it stores full prompts and
# responses, which would put patient context and transcript text in logs.

resource "aws_cloudwatch_log_group" "ai_actions" {
  name              = "${local.log_prefix}/ai-actions"
  retention_in_days = var.governance_ai_audit_retention_days
  kms_key_id        = aws_kms_key.governance.arn
}

# Defense in depth: records hold no text, but masking applies here too.
resource "aws_cloudwatch_log_data_protection_policy" "ai_actions" {
  log_group_name  = aws_cloudwatch_log_group.ai_actions.name
  policy_document = local.data_protection_policy
}
