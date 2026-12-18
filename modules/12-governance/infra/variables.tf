variable "deployment_name" {
  description = "Short lowercase deployment name, used in resource names and SSM paths."
  type        = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,19}$", var.deployment_name))
    error_message = "Use 2-20 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "aws_region" {
  description = "AWS Region for this module's resources."
  type        = string
}

variable "aws_account_id" {
  description = "Optional guard: the plan fails if your AWS credentials point at a different account."
  type        = string
  default     = null
}

variable "governance_budget_email" {
  description = "Email for the monthly CareConnect cost alert. null creates no budget."
  type        = string
  default     = null
}

variable "governance_monthly_budget_usd" {
  description = "Monthly cost budget for project=careconnect, in USD."
  type        = number
  default     = 10
}

variable "governance_create_trail" {
  description = "Create a CloudTrail trail for management events. Leave false if the account already has one (a second copy is charged)."
  type        = bool
  default     = false
}

variable "findings_retention_days" {
  description = "Retention for data protection findings."
  type        = number
  default     = 30
}

# ----------------------------------------------------------------- governed AI (Slice 2)

variable "ai_model_id" {
  description = "Amazon Bedrock model or inference profile for governed calls (parameters file: ai.model_id). Published for AI modules and the E10 harness."
  type        = string
  default     = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
}

variable "governance_ai_audit_retention_days" {
  description = "Retention for the AI action audit log group. Records hold IDs and outcomes, never text."
  type        = number
  default     = 90
}

variable "governance_guardrail_data_events" {
  description = "Record guardrail evaluations as CloudTrail data events (extra cost). Applies only to the trail this module creates (governance_create_trail)."
  type        = bool
  default     = false
}

variable "governance_guardrail_republish" {
  description = "Raise by one to publish a new PHI guardrail version from the same configuration (infra/bedrock.tf). Never lower it: 0 goes back to the first version."
  type        = number
  default     = 0
  validation {
    condition     = var.governance_guardrail_republish >= 0 && floor(var.governance_guardrail_republish) == var.governance_guardrail_republish
    error_message = "Use a whole number, 0 or more."
  }
}
variable "governed_ai" {
  description = "What the PHI guardrail masks and blocks (scenario pack: steps/6-governed-ai.yaml#guardrail)."
  type = object({
    pii_entities = list(string)
    regexes = optional(list(object({
      name        = string
      pattern     = string
      description = optional(string, "")
    })), [])
    denied_topics = optional(list(object({
      name       = string
      definition = string
      examples   = optional(list(string), [])
    })), [])
    blocked_input_message  = string
    blocked_output_message = string
    # Denied topics the evidence guardrail (evidence-guardrail.tf) leaves out: for document-reading calls that never reach a patient.
    evidence_excluded_topics = optional(list(string), [])
  })
  validation {
    condition     = alltrue([for n in var.governed_ai.evidence_excluded_topics : contains([for t in var.governed_ai.denied_topics : t.name], n)])
    error_message = "governed_ai.evidence_excluded_topics may name only topics in governed_ai.denied_topics."
  }
}

variable "ai_label" {
  description = "Label shown with AI-generated text (scenario pack: steps/6-governed-ai.yaml#ai_label)."
  type        = string
}

variable "harness_system_prompt" {
  description = "System prompt for the E10 harness's governed_helper entry point (scenario pack: steps/6-governed-ai.yaml#harness_system_prompt)."
  type        = string
}
