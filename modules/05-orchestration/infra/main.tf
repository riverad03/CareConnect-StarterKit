data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_region" "current" {}

locals {
  module     = "05-orchestration"
  prefix     = "careconnect-${var.deployment_name}-05"
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition
  region     = data.aws_region.current.region
  build      = "${path.module}/.build"

  # ------------------------------------------------------------ other modules' outputs (SSM)
  # The data sources mark every value sensitive; these are IDs, names and ARNs.
  outputs_of = {
    for m, d in data.aws_ssm_parameters_by_path.deps : m => zipmap(
    [for n in d.names : reverse(split("/", n))[0]], nonsensitive(d.values))
  }
  gov = local.outputs_of["12-governance"]
  # The Genesys secret and the nurse queue take their override variables when set (variables.tf, "other modules").
  credentials_arn        = var.genesys_secret_arn != null ? var.genesys_secret_arn : lookup(local.gov, "genesys_secret_arn", "")
  credentials_key_arn    = var.genesys_secret_kms_key_arn != null ? var.genesys_secret_kms_key_arn : lookup(local.gov, "kms_key_arn", "")
  guardrail_id           = lookup(local.gov, "guardrail_id", "")
  guardrail_arn          = lookup(local.gov, "guardrail_arn", "")
  guardrail_version      = lookup(local.gov, "guardrail_version", "")
  ai_audit_log_group     = lookup(local.gov, "ai_audit_log_group", "")
  ai_audit_log_group_arn = lookup(local.gov, "ai_audit_log_group_arn", "")
  ai_model_id            = lookup(local.gov, "ai_model_id", "")
  ai_label               = lookup(local.gov, "ai_label", "AI-generated")
  queue_ids              = jsondecode(lookup(local.outputs_of["01-front-door"], "queue_ids", "{}"))
  # The nurse queue: nurse_queue_id, else module 01's queue, else this module's
  # own stand-in (infra/standins.tf), so 05 can be tried without module 01.
  frontdoor_queue_id = lookup(local.queue_ids, var.nurse_queue_key, "")
  use_standin        = var.nurse_queue_id == null && local.frontdoor_queue_id == ""
  nurse_queue_id = (var.nurse_queue_id != null ? var.nurse_queue_id
    : !local.use_standin ? local.frontdoor_queue_id
  : genesyscloud_routing_queue.standin[0].id)

  level_ids = [for lv in var.triage_levels : lv.id]
  highest   = local.level_ids[0]

  # ------------------------------------------------------------ the governed model
  # An ID with a geography prefix (us., eu., apac., global.) is a cross-Region
  # inference profile: the role needs the profile and every model it routes to.
  model_is_profile = can(regex("^(us|eu|apac|global|us-gov|jp|au|ca)\\.", local.ai_model_id))
  model_arns = local.model_is_profile ? concat(
    [data.aws_bedrock_inference_profile.model[0].inference_profile_arn],
    [for m in data.aws_bedrock_inference_profile.model[0].models : m.model_arn],
  ) : ["arn:${local.partition}:bedrock:${local.region}::foundation-model/${local.ai_model_id}"]

  # ------------------------------------------------------------ what the steps function reads
  triage_config = jsonencode({
    levels               = var.triage_levels
    red_flags            = var.red_flags
    red_flag_level       = var.red_flag_level
    phrase_rules         = var.phrase_rules
    phrase_level         = var.phrase_level
    defaults             = var.triage_defaults
    texts                = var.triage_texts
    verification_prompts = var.verification_prompts
    ai_label             = local.ai_label
    ttl_days             = var.record_ttl_days
    genesys_region       = var.genesys_region
    genesys_credentials  = local.credentials_arn
  })
  governed_env = {
    CARECONNECT_AI_MODEL_ID        = local.ai_model_id
    CARECONNECT_GUARDRAIL_ID       = local.guardrail_id
    CARECONNECT_GUARDRAIL_VERSION  = local.guardrail_version
    CARECONNECT_AI_AUDIT_LOG_GROUP = local.ai_audit_log_group
    CARECONNECT_MODULE             = local.module
    CARECONNECT_DEPLOYMENT         = var.deployment_name
  }
}

data "aws_ssm_parameters_by_path" "deps" {
  for_each = toset(["12-governance", "01-front-door"])
  path     = "/careconnect/${var.deployment_name}/${each.key}"
}

data "aws_bedrock_inference_profile" "model" {
  count                = local.model_is_profile ? 1 : 0
  inference_profile_id = local.ai_model_id
}

resource "terraform_data" "checks" {
  input = local.account_id

  lifecycle {
    precondition {
      condition     = var.aws_account_id == null || var.aws_account_id == local.account_id
      error_message = "Your AWS credentials point at a different account than aws_account_id."
    }
    precondition {
      condition     = alltrue([for v in [local.credentials_arn, local.credentials_key_arn, local.guardrail_arn, local.guardrail_version, local.ai_audit_log_group_arn, local.ai_model_id] : v != ""])
      error_message = "Module 12's Genesys secret, guardrail, model or AI audit log group wasn't found. Deploy 12-governance first, with the same deployment name. (The secret can also come from genesys_secret_arn and genesys_secret_kms_key_arn.)"
    }
    precondition {
      condition = alltrue([for l in concat([var.red_flag_level, var.phrase_level, var.triage_defaults.otherwise],
        values(var.triage_defaults.intents), values(var.triage_defaults.handoff_categories),
      values(var.triage_defaults.reason_codes)) : contains(local.level_ids, l)])
      error_message = "Every level in the triage rules must be one of triage_levels: ${join(", ", local.level_ids)}."
    }
  }
}
