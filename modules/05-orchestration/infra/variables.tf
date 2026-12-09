# ----------------------------------------------------------------- deployment

variable "deployment_name" {
  description = "Short lowercase deployment name, used in resource names and SSM paths. Must match modules 12 and 01."
  type        = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,19}$", var.deployment_name))
    error_message = "Use 2-20 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "aws_region" {
  description = "AWS Region for this module's resources (the same as module 12)."
  type        = string
}

variable "aws_account_id" {
  description = "Optional guard: the plan fails if your AWS credentials point at a different account."
  type        = string
  default     = null
}

variable "genesys_region" {
  description = "Genesys Cloud region (for example us-west-2)."
  type        = string
}

variable "adapters_orchestrator" {
  description = "How triage is orchestrated: architect_workflow (GA path, built) or orchestrator (built when Genesys Cloud Orchestrator is GA)."
  type        = string
  default     = "architect_workflow"
  validation {
    condition     = var.adapters_orchestrator == "architect_workflow"
    error_message = "Only the GA path (architect_workflow) is built in v1. The orchestrator adapter arrives when Genesys Cloud Orchestrator is GA."
  }
}

# ----------------------------------------------------------------- other modules (deployed outputs)
variable "genesys_secret_arn" {
  description = "Secrets Manager secret with the Genesys OAuth client ({client_id, client_secret}). Null = module 12's output."
  type        = string
  default     = null
}
variable "genesys_secret_kms_key_arn" {
  description = "KMS key that encrypts genesys_secret_arn. Null = module 12's output."
  type        = string
  default     = null
}
variable "nurse_queue_id" {
  description = <<-EOT
    Genesys Cloud queue ID for triaged message conversations. Leave null to look up nurse_queue_key in module 01's published
    output (/careconnect/<deployment>/01-front-door/queue_ids), or, without module 01, to use this module's stand-in queue
    (infra/standins.tf). Set it to use a queue you already have.
  EOT
  type        = string
  default     = null
}
# ----------------------------------------------------------------- scenario (from the scenario pack)

variable "triage_levels" {
  description = "Triage levels, highest first, with the nurse-facing label and the routing priority each sets (rules/triage.yaml#levels)."
  type        = list(object({ id = string, label = string, priority = number }))
  validation {
    condition     = length(var.triage_levels) > 0 && alltrue([for lv in var.triage_levels : can(regex("^[a-z][a-z0-9_]{1,39}$", lv.id)) && lv.priority >= 0])
    error_message = "triage_levels needs at least one level; IDs are lowercase identifiers and priorities are 0 or more."
  }
}

variable "red_flag_level" {
  description = "The level any red flag gives (rules/triage.yaml#red_flag_level)."
  type        = string
}

variable "phrase_rules" {
  description = "Phrase rules below the red-flag level: id, nurse-facing label, phrases (rules/triage.yaml#phrase_rules)."
  type        = list(object({ id = string, label = string, phrases = list(string) }))
}

variable "phrase_level" {
  description = "The level phrase_rules give (rules/triage.yaml#phrase_level)."
  type        = string
}

variable "triage_defaults" {
  description = "Levels when no phrase matches: by module 01 intent, by module 03 handoff category, and otherwise (rules/triage.yaml#defaults)."
  type = object({
    intents            = map(string)
    handoff_categories = map(string)
    reason_codes       = optional(map(string), {})
    otherwise          = string
  })
}

variable "nurse_queue_key" {
  description = "The module 01 queue key whose conversations get triaged (rules/triage.yaml#queue)."
  type        = string
}

variable "red_flags" {
  description = "Red-flag phrases (rules/red-flags.yaml). Any of them gives red_flag_level."
  type        = list(string)
}

variable "triage_texts" {
  description = "The summary prompt and the fixed texts the nurse sees when the summary or triage is unavailable (prompts/triage.yaml#triage)."
  type = object({
    summary_system      = string
    summary_unavailable = string
    triage_unavailable  = string
    default_reason      = string
  })
}

variable "verification_prompts" {
  description = "Module 01's prompts (steps/1-front-door.yaml#prompts). The patient's answers to its identifier questions are dropped before triage reads the chat."
  type        = map(string)
}

# ----------------------------------------------------------------- module options

variable "record_ttl_days" {
  description = "How long triage records (IDs, level, rule IDs; no text) are kept."
  type        = number
  default     = 7
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention for the functions, the state machine and the API (demo default)."
  type        = number
  default     = 7
}
