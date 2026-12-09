# ----------------------------------------------------------------- deployment

variable "deployment_name" {
  description = "Short lowercase deployment name, used in resource names and SSM paths. Must match modules 12 and 06."
  type        = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,19}$", var.deployment_name))
    error_message = "Use 2-20 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "aws_region" {
  description = "AWS Region for this module's resources (the same as modules 12 and 06). Bedrock Knowledge Bases, S3 Vectors and the embedding model must be available there."
  type        = string
}

variable "aws_account_id" {
  description = "Optional guard: the plan fails if your AWS credentials point at a different account."
  type        = string
  default     = null
}

# ----------------------------------------------------------------- other modules (deployed outputs)
variable "transcripts" {
  description = <<-EOT
    Module 06's transcript table (with its KMS key) and insights event bus. Leave null to read module 06's published outputs
    (/careconnect/<deployment>/06-transcription-sentiment/transcript_table_name, transcript_table_arn,
    transcript_kms_key_arn, insights_bus_name). Set it to use your own.
  EOT
  type = object({
    table_name  = string
    table_arn   = string
    kms_key_arn = string
    bus_name    = string
  })
  default = null
}
# ----------------------------------------------------------------- scenario (from the scenario pack)

variable "kb_documents" {
  description = "Knowledge base documents: [{doc_id, title, body}]. In the CareConnect repo, from journey/<pack>/knowledge-base/documents.yaml."
  type = list(object({
    doc_id = string
    title  = string
    body   = string
  }))
  validation {
    condition     = length(var.kb_documents) > 0 && alltrue([for d in var.kb_documents : can(regex("^[a-z0-9][a-z0-9-]{0,63}$", d.doc_id))])
    error_message = "Give at least one document; doc_id is lowercase letters, digits and hyphens."
  }
}

variable "suggest_system_prompt" {
  description = "System prompt for live suggestions (scenario pack prompts/agent-assist.yaml)."
  type        = string
}

variable "summary_system_prompt" {
  description = "System prompt for the call summary (scenario pack prompts/agent-assist.yaml)."
  type        = string
}

variable "summary_sections" {
  description = "Summary sections in display order: [{key, label}]. A list-valued section (for example follow-ups) is returned as a list."
  type = list(object({
    key   = string
    label = string
  }))
}

variable "red_flags" {
  description = "Phrases that add the escalation suggestion when the patient says them (scenario pack rules/red-flags.yaml)."
  type        = list(string)
}

variable "red_flag_escalation" {
  description = "The escalation suggestion: {text, doc_id}. doc_id must be one of kb_documents."
  type = object({
    text   = string
    doc_id = string
  })
}

# ----------------------------------------------------------------- module options

variable "embedding_model_id" {
  description = "Bedrock embedding model for the knowledge base. The vector index dimension must match it."
  type        = string
  default     = "amazon.titan-embed-text-v2:0"
}

variable "embedding_dimensions" {
  description = "Vector dimension of the embedding model (Titan Text Embeddings V2: 256, 512 or 1024)."
  type        = number
  default     = 1024
}

variable "min_relevance" {
  description = "Retrieved passages scoring below this are ignored. Tuned in the sandbox."
  type        = number
  default     = 0.55
}

variable "passages" {
  description = "How many passages to retrieve for each suggestion."
  type        = number
  default     = 3
}

variable "suggest_window_seconds" {
  description = "At most one suggestion per call in this many seconds."
  type        = number
  default     = 10
}

variable "summary_delay_seconds" {
  description = "Wait this long after CallEnded before summarizing, so the call's last utterances are stored (module 06 README)."
  type        = number
  default     = 15
}

variable "retention_hours" {
  description = "How long suggestions and summaries are kept (DynamoDB TTL). Matches module 06's transcripts."
  type        = number
  default     = 24
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention for the functions (demo default)."
  type        = number
  default     = 7
}
