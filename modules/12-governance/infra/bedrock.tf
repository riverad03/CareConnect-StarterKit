# ----------------------------------------------------------------- the PHI guardrail
#
# Every CareConnect model call goes through this guardrail (shared helper
# careconnect_lib/bedrock.py), and IAM refuses calls without it (condition key
# bedrock:GuardrailIdentifier; see modules/README.md section 10).
#
# Masking must be switched on for each direction. With only `action` set,
# Converse masks the model's reply but sends the real values to the model
# (found in the sandbox, 28 Oct 2026). With input_action/input_enabled, the
# model receives {NAME}, {PHONE}, {DATE_OF_BIRTH} instead of the values.
# tests/test_guardrail_config.py fails if an entry misses a direction.

locals {
  # Content filters: MEDIUM, not HIGH, so patients can describe symptoms or
  # injuries without being blocked. Prompt attacks are input-only.
  content_filters = ["HATE", "INSULTS", "SEXUAL", "VIOLENCE", "MISCONDUCT"]

  # A change to the guardrail's configuration publishes a new version.
  guardrail_config_hash = sha256(jsonencode({
    # evidence_excluded_topics belongs to the evidence guardrail only: changing it must not publish a new PHI version.
    governed_ai     = { for k, v in var.governed_ai : k => v if k != "evidence_excluded_topics" }
    content_filters = local.content_filters
  }))
}

resource "aws_bedrock_guardrail" "phi" {
  #checkov:skip=CKV_AWS_381:The guardrail holds configuration, not patient data. A customer-managed key would require every AI role to hold kms:Decrypt on module 12's key.
  name                      = "${local.prefix}-phi"
  description               = "CareConnect ${var.deployment_name}: mask patient identifiers, block prompt attacks and denied topics. Demo only."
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
    for_each = length(var.governed_ai.denied_topics) > 0 ? [1] : []
    content {
      dynamic "topics_config" {
        for_each = { for t in var.governed_ai.denied_topics : t.name => t }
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

# Callers always use a published version, never DRAFT.
#
# skip_destroy keeps the previous version when a config change publishes a new
# one. AI modules read the version from SSM at apply time, so until each one is
# re-applied it still calls the old version; deleting it would make their calls
# fail (seen in the sandbox: ValidationException for ~20 s during an update).
# Destroying the guardrail itself (teardown) removes every version.
resource "aws_bedrock_guardrail_version" "phi" {
  guardrail_arn = aws_bedrock_guardrail.phi.guardrail_arn
  description   = "config ${substr(local.guardrail_config_hash, 0, 16)}"
  skip_destroy  = true

  lifecycle {
    replace_triggered_by = [terraform_data.guardrail_config]
  }
}

resource "terraform_data" "guardrail_config" {
  input = local.guardrail_config_hash
}

# Republish: a new version from the same configuration (parameters file:
# governance.guardrail_republish). A published version is a snapshot, but its
# results can still change over time (on one deployment, an E10 case that a
# version once blocked later got through). Raising the number adds a version
# without touching the first one: the first raise plans one create plus
# in-place updates, and later raises replace only this resource (skip_destroy
# keeps the version it held). Callers use the newest version (local below);
# re-apply the AI modules so their IAM condition and environment pick it up.
# scripts/preflight.py's guardrail drift probe shows when a republish may help.
resource "aws_bedrock_guardrail_version" "phi_republished" {
  count         = var.governance_guardrail_republish > 0 ? 1 : 0
  guardrail_arn = aws_bedrock_guardrail.phi.guardrail_arn
  description   = "config ${substr(local.guardrail_config_hash, 0, 16)} republish ${var.governance_guardrail_republish}"
  skip_destroy  = true

  # One version at a time: Bedrock numbers versions per guardrail.
  depends_on = [aws_bedrock_guardrail_version.phi]

  lifecycle {
    replace_triggered_by = [terraform_data.guardrail_config]
  }
}

locals {
  # The version every governed call uses (published to SSM as guardrail_version).
  phi_guardrail_version = (var.governance_guardrail_republish > 0
    ? aws_bedrock_guardrail_version.phi_republished[0].version
  : aws_bedrock_guardrail_version.phi.version)
}
