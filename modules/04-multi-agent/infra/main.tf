data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_region" "current" {}

locals {
  module     = "04-multi-agent"
  prefix     = "careconnect-${var.deployment_name}-04"
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition
  region     = data.aws_region.current.region
  build      = "${path.module}/.build"

  # AgentCore runtime names allow letters, digits and underscores only.
  runtime_name = "careconnect_${replace(var.deployment_name, "-", "_")}_04_pa_agent"

  # ------------------------------------------------------------ other modules' outputs (SSM)
  # The data sources mark every value sensitive; these are IDs, names and ARNs.
  outputs_of = {
    for m, d in data.aws_ssm_parameters_by_path.deps : m => zipmap(
    [for n in d.names : reverse(split("/", n))[0]], nonsensitive(d.values))
  }
  gov               = local.outputs_of["12-governance"]
  guardrail_id      = lookup(local.gov, "guardrail_id", "")
  guardrail_arn     = lookup(local.gov, "guardrail_arn", "")
  guardrail_version = lookup(local.gov, "guardrail_version", "")
  # The evidence guardrail (module 12's evidence-guardrail.tf): for the investigator and the verifier only, which read clinical
  # documents and never reach a patient. Everything patient-facing (the specialist's explanation) keeps the PHI guardrail above.
  evidence_guardrail_id      = lookup(local.gov, "evidence_guardrail_id", "")
  evidence_guardrail_arn     = lookup(local.gov, "evidence_guardrail_arn", "")
  evidence_guardrail_version = lookup(local.gov, "evidence_guardrail_version", "")
  # Module 12's Genesys Cloud service credential: the recheck asks Genesys whether the reviewer still holds the role.
  genesys_secret_arn     = lookup(local.gov, "genesys_secret_arn", "")
  governance_kms_key_arn = lookup(local.gov, "kms_key_arn", "")
  ai_audit_log_group     = lookup(local.gov, "ai_audit_log_group", "")
  ai_audit_log_group_arn = lookup(local.gov, "ai_audit_log_group_arn", "")
  ai_model_id            = lookup(local.gov, "ai_model_id", "")
  ai_label               = lookup(local.gov, "ai_label", "AI-generated")

  ehr_read_function_name  = coalesce(var.ehr_read_function_name, lookup(local.outputs_of["08-ehr-data"], "read_function_name", "-"))
  ehr_read_function_arn   = "arn:${local.partition}:lambda:${local.region}:${local.account_id}:function:${local.ehr_read_function_name}"
  ehr_write_function_name = coalesce(var.ehr_write_function_name, lookup(local.outputs_of["08-ehr-data"], "write_function_name", "-"))
  ehr_write_function_arn  = "arn:${local.partition}:lambda:${local.region}:${local.account_id}:function:${local.ehr_write_function_name}"

  # ------------------------------------------------------------ the governed model
  # An ID with a geography prefix (us., eu., apac., global.) is a cross-Region
  # inference profile: the role needs the profile and every model it routes to.
  model_is_profile = can(regex("^(us|eu|apac|global|us-gov|jp|au|ca)\\.", local.ai_model_id))
  model_arns = local.model_is_profile ? concat(
    [data.aws_bedrock_inference_profile.model[0].inference_profile_arn],
    [for m in data.aws_bedrock_inference_profile.model[0].models : m.model_arn],
  ) : ["arn:${local.partition}:bedrock:${local.region}::foundation-model/${local.ai_model_id}"]

  governed_env = {
    CARECONNECT_AI_MODEL_ID        = local.ai_model_id
    CARECONNECT_GUARDRAIL_ID       = local.guardrail_id
    CARECONNECT_GUARDRAIL_VERSION  = local.guardrail_version
    CARECONNECT_AI_AUDIT_LOG_GROUP = local.ai_audit_log_group
    CARECONNECT_MODULE             = local.module
    CARECONNECT_DEPLOYMENT         = var.deployment_name
  }
  # The investigator's and the verifier's calls: the evidence guardrail, and their own model when investigation.model_id is set.
  evidence_governed_env = merge(local.governed_env, {
    CARECONNECT_GUARDRAIL_ID      = local.evidence_guardrail_id
    CARECONNECT_GUARDRAIL_VERSION = local.evidence_guardrail_version
    CARECONNECT_AI_MODEL_ID       = local.investigation_call_model_id
  })
  # ------------------------------------------------------------ the investigation's model (investigation.model_id, default ai.model_id)
  investigation_model_id         = coalesce(var.investigation_model_id, local.ai_model_id)
  investigation_model_is_profile = can(regex("^(us|eu|apac|global|us-gov|jp|au|ca)\\.", local.investigation_model_id))
  investigation_underlying_arns = local.investigation_model_id == local.ai_model_id ? local.model_arns : (
    local.investigation_model_is_profile ? concat(
      [data.aws_bedrock_inference_profile.investigation_model[0].inference_profile_arn],
      [for m in data.aws_bedrock_inference_profile.investigation_model[0].models : m.model_arn],
    ) : ["arn:${local.partition}:bedrock:${local.region}::foundation-model/${local.investigation_model_id}"]
  )
  # The application inference profile (investigation_profile.tf) that copies the investigation model, so Cost Explorer shows its Bedrock
  # cost by tag. Only when the investigation is on; the investigator and the verifier call it, and nothing patient-facing does. The
  # role may call that profile and, as before, the model (or system profile) it copies.
  investigation_profile_source = local.investigation_model_id == local.ai_model_id ? (
    local.model_is_profile ? data.aws_bedrock_inference_profile.model[0].inference_profile_arn : "arn:${local.partition}:bedrock:${local.region}::foundation-model/${local.ai_model_id}"
    ) : (
    local.investigation_model_is_profile ? data.aws_bedrock_inference_profile.investigation_model[0].inference_profile_arn : "arn:${local.partition}:bedrock:${local.region}::foundation-model/${local.investigation_model_id}"
  )
  investigation_call_model_id = var.investigation_enabled ? aws_bedrock_inference_profile.investigation[0].arn : local.investigation_model_id
  investigation_model_arns    = var.investigation_enabled ? concat([aws_bedrock_inference_profile.investigation[0].arn], local.investigation_underlying_arns) : local.investigation_underlying_arns

  # ------------------------------------------------------------ what the agent reads (S3, KMS-encrypted)
  agent_config = jsonencode({
    procedures   = var.procedures
    rules        = var.rules
    default_rule = var.default_rule
    reasons      = var.reasons
    agent        = var.agent
    ai_label     = local.ai_label
  })

  determinations = ["not_required", "required", "more_information_needed"]
  agent_zip      = "${local.build}/agent.zip"
}

data "aws_ssm_parameters_by_path" "deps" {
  for_each = toset(["12-governance", "08-ehr-data"])
  path     = "/careconnect/${var.deployment_name}/${each.key}"
}

# Only when the investigation has its own model and it is an inference profile.
data "aws_bedrock_inference_profile" "investigation_model" {
  count                = var.investigation_enabled && var.investigation_model_id != null && can(regex("^(us|eu|apac|global|us-gov|jp|au|ca)\\.", coalesce(var.investigation_model_id, "x"))) ? 1 : 0
  inference_profile_id = var.investigation_model_id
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
      condition     = alltrue([for v in [local.guardrail_arn, local.guardrail_version, local.ai_audit_log_group_arn, local.ai_model_id] : v != ""])
      error_message = "Module 12's guardrail, model or AI audit log group wasn't found. Deploy 12-governance first, with the same deployment name."
    }
    precondition {
      condition     = local.ehr_read_function_name != "-" && local.ehr_write_function_name != "-"
      error_message = "Module 08's read or write function wasn't found. Deploy 08-ehr-data first (with the step 3 scenario inputs), or set ehr_read_function_name and ehr_write_function_name."
    }
    precondition {
      condition     = !var.investigation_enabled || alltrue([for v in [local.evidence_guardrail_id, local.evidence_guardrail_arn, local.evidence_guardrail_version] : v != ""])
      error_message = "investigation_enabled needs module 12's evidence guardrail (evidence_guardrail_id, _arn, _version in SSM). Re-apply 12-governance first."
    }
    precondition {
      condition     = !var.investigation_enabled || (local.genesys_secret_arn != "" && local.governance_kms_key_arn != "")
      error_message = "investigation_enabled needs module 12's Genesys secret and key (genesys_secret_arn, kms_key_arn in SSM): the recheck reads the reviewer's roles with it."
    }
    precondition {
      condition     = !var.investigation_enabled || var.genesys_region != null
      error_message = "investigation_enabled needs genesys_region (so the review API can resolve a reviewer's token)."
    }
    precondition {
      condition     = !var.investigation_enabled || var.genesys_org_id != null
      error_message = "investigation_enabled needs genesys_org_id (parameter genesys.org_id): the review panel's chat-end event source is named with it."
    }
    precondition {
      condition     = !var.investigation_enabled || fileexists("${path.module}/../web/dist/index.html")
      error_message = "The review panel isn't built. Run `npm ci && npm run build` in modules/04-multi-agent/web (Node 22) before apply."
    }
    precondition {
      condition     = !var.investigation_enabled || fileexists(local.investigator_zip)
      error_message = "The investigator package isn't built. From modules/04-multi-agent, run: uv run --python 3.12 python src/build_agent.py --investigator"
    }
    precondition {
      condition     = fileexists(local.agent_zip)
      error_message = "The agent package isn't built. From modules/04-multi-agent, run: uv run --python 3.12 python src/build_agent.py"
    }
    precondition {
      condition = alltrue(concat(
        [for by_plan in values(var.rules) : alltrue([for r in values(by_plan) :
        contains(local.determinations, r.determination) && (r.unless == null || contains(local.determinations, try(r.unless.determination, "")))])],
        [contains(local.determinations, var.default_rule.determination)],
        [for d in var.case.offer_for : contains(local.determinations, d)],
        [for p in keys(var.rules) : contains([for x in var.procedures : x.id], p)],
      ))
      error_message = "Every determination must be one of ${join(", ", local.determinations)}, and every rule must name a procedure in procedures."
    }
  }
}
