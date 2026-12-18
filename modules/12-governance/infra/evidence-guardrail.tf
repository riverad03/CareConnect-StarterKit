# ----------------------------------------------------------------- the evidence guardrail
#
# For model calls that read clinical documents and never talk to a patient (module 04's evidence investigator and verifier).
# The same as the PHI guardrail (bedrock.tf), with one difference: it leaves out the denied topics the scenario names in
# governed_ai.evidence_excluded_topics.
#
# Why: a denied topic that stops patient-facing chat from saying what condition someone has also blocks a clinical note that
# records a condition, because the guardrail checks document text as input. A model whose job is to find whether a note
# documents a condition can't read that note (sandbox, December 2026: the specialist's note was blocked). Everything else that
# protects this path stays: identifier masking both ways, the prompt-attack filter on input (hostile notes), the content
# filters, and every other denied topic.
#
# Use it only where nothing the model writes reaches a patient: the investigator writes no prose (forced tool use), the verifier
# returns enums, and the patient hears fixed wording from the scenario pack. Patient-facing calls keep the PHI guardrail.
locals {
  evidence_topics = [for t in var.governed_ai.denied_topics : t if !contains(var.governed_ai.evidence_excluded_topics, t.name)]
  evidence_config_hash = sha256(jsonencode({
    governed_ai     = var.governed_ai
    content_filters = local.content_filters
    topics          = local.evidence_topics
  }))
}
resource "aws_bedrock_guardrail" "evidence" {
  #checkov:skip=CKV_AWS_381:The guardrail holds configuration, not patient data. A customer-managed key would require every AI role to hold kms:Decrypt on module 12's key.
  name                      = "${local.prefix}-evidence"
  description               = "CareConnect ${var.deployment_name}: the PHI guardrail for document-reading calls that never reach a patient. Demo only."
  blocked_input_messaging   = var.governed_ai.blocked_input_message
  blocked_outputs_messaging = var.governed_ai.blocked_output_message
  sensitive_information_policy_config {
    dynamic "pii_entities_config" {
      for_each = toset(var.governed_ai.pii_entities)
      content {
        type           = pii_entities_config.value
        action         = "ANONYMIZE"
        input_action   = "ANONYMIZE"
        input_enabled  = true
        output_action  = "ANONYMIZE"
        output_enabled = true
      }
    }
    dynamic "regexes_config" {
      for_each = { for r in var.governed_ai.regexes : r.name => r }
      content {
        name           = regexes_config.value.name
        description    = regexes_config.value.description
        pattern        = regexes_config.value.pattern
        action         = "ANONYMIZE"
        input_action   = "ANONYMIZE"
        input_enabled  = true
        output_action  = "ANONYMIZE"
        output_enabled = true
      }
    }
  }
  content_policy_config {
    filters_config {
      type            = "PROMPT_ATTACK"
      input_strength  = "HIGH"
      output_strength = "NONE"
    }
    dynamic "filters_config" {
      for_each = toset(local.content_filters)
      content {
        type            = filters_config.value
        input_strength  = "MEDIUM"
        output_strength = "MEDIUM"
      }
    }
  }
  dynamic "topic_policy_config" {
    for_each = length(local.evidence_topics) > 0 ? [1] : []
    content {
      dynamic "topics_config" {
        for_each = { for t in local.evidence_topics : t.name => t }
        content {
          name       = topics_config.value.name
          definition = topics_config.value.definition
          examples   = topics_config.value.examples
          type       = "DENY"
        }
      }
    }
  }
}
# A published version, as for the PHI guardrail. A configuration change publishes a new one; skip_destroy keeps the old one so
# module 04 keeps working until it is re-applied.
resource "aws_bedrock_guardrail_version" "evidence" {
  guardrail_arn = aws_bedrock_guardrail.evidence.guardrail_arn
  description   = "config ${substr(local.evidence_config_hash, 0, 16)}"
  skip_destroy  = true
  lifecycle {
    replace_triggered_by = [terraform_data.evidence_guardrail_config]
  }
}
resource "terraform_data" "evidence_guardrail_config" {
  input = local.evidence_config_hash
}
