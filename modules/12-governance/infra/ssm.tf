# Outputs other modules read. Modules attach data_protection_policy to their
# own log groups (with a local fallback when module 12 isn't deployed), and
# grant their functions read access to the secret when they need Genesys APIs.

locals {
  published = {
    data_protection_policy = local.data_protection_policy
    findings_log_group     = aws_cloudwatch_log_group.findings.name
    genesys_secret_name    = aws_secretsmanager_secret.genesys_oauth.name
    genesys_secret_arn     = aws_secretsmanager_secret.genesys_oauth.arn
    kms_key_arn            = aws_kms_key.governance.arn
    # Governed AI (Slice 2): what AI modules and the E10 harness use.
    guardrail_id           = aws_bedrock_guardrail.phi.guardrail_id
    guardrail_arn          = aws_bedrock_guardrail.phi.guardrail_arn
    guardrail_version      = local.phi_guardrail_version
    ai_audit_log_group     = aws_cloudwatch_log_group.ai_actions.name
    ai_audit_log_group_arn = aws_cloudwatch_log_group.ai_actions.arn
    ai_model_id            = var.ai_model_id
    ai_label               = var.ai_label
    harness_system_prompt  = var.harness_system_prompt
    # Document-reading calls that never reach a patient (infra/evidence-guardrail.tf): module 04's investigator and verifier only.
    evidence_guardrail_id      = aws_bedrock_guardrail.evidence.guardrail_id
    evidence_guardrail_arn     = aws_bedrock_guardrail.evidence.guardrail_arn
    evidence_guardrail_version = aws_bedrock_guardrail_version.evidence.version
    # Release harness judge only (infra/eval-guardrail.tf); no module role may use it.
    eval_guardrail_id      = aws_bedrock_guardrail.eval.guardrail_id
    eval_guardrail_version = aws_bedrock_guardrail_version.eval.version
  }
}

resource "aws_ssm_parameter" "published" {
  #checkov:skip=CKV2_AWS_34:Names, ARNs and a policy document, not secrets; SecureString would make every module need KMS access.
  for_each = local.published

  name  = "${local.ssm_prefix}/${each.key}"
  type  = "String"
  tier  = "Standard"
  value = each.value
}
