data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_region" "current" {}

locals {
  module     = "07-agent-assist"
  prefix     = "careconnect-${var.deployment_name}-07"
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition
  region     = data.aws_region.current.region

  # ------------------------------------------------------------ other modules' outputs (SSM)
  # The data sources mark every value sensitive; these are names, ARNs and
  # labels, never secrets.
  governance_path  = "/careconnect/${var.deployment_name}/12-governance"
  governance       = zipmap(data.aws_ssm_parameters_by_path.governance.names, nonsensitive(data.aws_ssm_parameters_by_path.governance.values))
  transcripts_path = "/careconnect/${var.deployment_name}/06-transcription-sentiment"
  transcripts      = zipmap(data.aws_ssm_parameters_by_path.transcripts.names, nonsensitive(data.aws_ssm_parameters_by_path.transcripts.values))

  guardrail_id           = lookup(local.governance, "${local.governance_path}/guardrail_id", "")
  guardrail_arn          = lookup(local.governance, "${local.governance_path}/guardrail_arn", "")
  guardrail_version      = lookup(local.governance, "${local.governance_path}/guardrail_version", "")
  ai_audit_log_group     = lookup(local.governance, "${local.governance_path}/ai_audit_log_group", "")
  ai_audit_log_group_arn = lookup(local.governance, "${local.governance_path}/ai_audit_log_group_arn", "")
  ai_model_id            = lookup(local.governance, "${local.governance_path}/ai_model_id", "")
  ai_label               = lookup(local.governance, "${local.governance_path}/ai_label", "AI-generated")

  # Module 06's values take var.transcripts when it's set (variables.tf, "other modules").
  transcript_table_name  = var.transcripts != null ? var.transcripts.table_name : lookup(local.transcripts, "${local.transcripts_path}/transcript_table_name", "")
  transcript_table_arn   = var.transcripts != null ? var.transcripts.table_arn : lookup(local.transcripts, "${local.transcripts_path}/transcript_table_arn", "")
  transcript_kms_key_arn = var.transcripts != null ? var.transcripts.kms_key_arn : lookup(local.transcripts, "${local.transcripts_path}/transcript_kms_key_arn", "")
  insights_bus_name      = var.transcripts != null ? var.transcripts.bus_name : lookup(local.transcripts, "${local.transcripts_path}/insights_bus_name", "")

  # ------------------------------------------------------------ the governed model
  # An ID with a geography prefix (us., eu., apac., global.) is a cross-Region
  # inference profile: the role needs the profile and every model it routes to.
  model_is_profile = can(regex("^(us|eu|apac|global|us-gov|jp|au|ca)\\.", local.ai_model_id))
  model_arns = local.model_is_profile ? concat(
    [data.aws_bedrock_inference_profile.model[0].inference_profile_arn],
    [for m in data.aws_bedrock_inference_profile.model[0].models : m.model_arn],
  ) : ["arn:${local.partition}:bedrock:${local.region}::foundation-model/${local.ai_model_id}"]

  embedding_model_arn = "arn:${local.partition}:bedrock:${local.region}::foundation-model/${var.embedding_model_id}"

  # ------------------------------------------------------------ what the functions read
  assist_config = jsonencode({
    transcript_table       = local.transcript_table_name
    assist_table           = aws_dynamodb_table.assist.name
    assist_bus             = aws_cloudwatch_event_bus.assist.name
    knowledge_base_id      = aws_bedrockagent_knowledge_base.procedures.id
    ai_label               = local.ai_label
    summary_label          = "${local.ai_label} Draft for the nurse to review before use."
    min_relevance          = var.min_relevance
    passages               = var.passages
    suggest_window_seconds = var.suggest_window_seconds
    retention_hours        = var.retention_hours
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

data "aws_ssm_parameters_by_path" "governance" {
  path = local.governance_path
}

data "aws_ssm_parameters_by_path" "transcripts" {
  path = local.transcripts_path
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
      condition     = alltrue([for v in [local.transcript_table_arn, local.transcript_kms_key_arn, local.insights_bus_name] : v != ""])
      error_message = "Module 06's transcript table or insights bus wasn't found. Deploy 06-transcription-sentiment first, with the same deployment name, or set transcripts."
    }
    precondition {
      condition     = contains([for d in var.kb_documents : d.doc_id], var.red_flag_escalation.doc_id)
      error_message = "red_flag_escalation.doc_id must be one of the kb_documents."
    }
  }
}
