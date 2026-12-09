# ----------------------------------------------------------------- the eval-judge guardrail
#
# For the release harnesses' judge model only (scripts/release/e9_grounding.py,
# and e10_redteam.py when it judges an AI output). A judge has to reason about
# exactly what the PHI guardrail's denied topics forbid, so the PHI guardrail
# blocks every judge call (sandbox, 30 Oct 2026). This guardrail keeps the same
# identifier masking in both directions, and nothing else: no denied topics,
# and no prompt-attack filter (the red-team inputs the judge reads contain
# injection attempts on purpose).
#
# Judge calls still go through the governed helper and write AI audit records.
# Their input is the synthetic eval sets in the scenario pack, never a live
# conversation. No module's role is allowed to use this guardrail: the IAM
# condition in every AI module names the PHI guardrail only.

resource "aws_bedrock_guardrail" "eval" {
  #checkov:skip=CKV_AWS_381:The guardrail holds configuration, not patient data.
  name                      = "${local.prefix}-eval-judge"
  description               = "CareConnect ${var.deployment_name}: identifier masking for the eval judge only (synthetic eval data). Demo only."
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
}

resource "aws_bedrock_guardrail_version" "eval" {
  guardrail_arn = aws_bedrock_guardrail.eval.guardrail_arn
  description   = "config ${substr(local.eval_guardrail_config_hash, 0, 16)}"
  skip_destroy  = true

  lifecycle {
    replace_triggered_by = [terraform_data.eval_guardrail_config]
  }
}

locals {
  eval_guardrail_config_hash = sha256(jsonencode({
    pii_entities = var.governed_ai.pii_entities
    regexes      = var.governed_ai.regexes
  }))
}

resource "terraform_data" "eval_guardrail_config" {
  input = local.eval_guardrail_config_hash
}
