# ----------------------------------------------------------------- deployment

variable "deployment_name" {
  description = "Short lowercase deployment name, used in resource names and SSM paths."
  type        = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,19}$", var.deployment_name))
    error_message = "Use 2-20 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "aws_region" {
  description = "AWS Region for this module's resources. The Genesys Cloud integration delivers events here."
  type        = string
}

variable "aws_account_id" {
  description = "Optional guard: the plan fails if your AWS credentials point at a different account."
  type        = string
  default     = null
}

# ----------------------------------------------------------------- Genesys Cloud

variable "genesys_org_id" {
  description = "Genesys Cloud organization ID. It's part of the partner event source name."
  type        = string
  validation {
    condition     = can(regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", var.genesys_org_id))
    error_message = "Set genesys_org_id to your Genesys Cloud organization ID (a UUID)."
  }
}

variable "genesys_region" {
  description = "Genesys Cloud region (for example us-west-2). The function calls the Platform API there."
  type        = string
}

variable "topic_filters" {
  description = "Genesys Cloud topics the EventBridge integration publishes. Only after-call work is needed for step 7."
  type        = list(string)
  default     = ["v2.detail.events.conversation.{id}.acw"]
}

# ----------------------------------------------------------------- other modules (deployed outputs)

variable "wrapup_code_ids" {
  description = <<-EOT
    Scenario wrap-up key -> Genesys Cloud wrap-up code ID. Leave null to read module 01's
    published output (/careconnect/<deployment>/01-front-door/wrapup_code_ids). Set it to use
    wrap-up codes you already have.
  EOT
  type        = map(string)
  default     = null
}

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

# ----------------------------------------------------------------- scenario (from the scenario pack)

variable "follow_up" {
  description = "Tasks and reminders per wrap-up key (scenario pack: steps/7-follow-up.yaml#wrap_up_codes)."
  type = map(object({
    name = optional(string, "")
    tasks = optional(list(object({
      id           = string
      title        = string
      due_in_hours = number
    })), [])
    reminders = optional(list(object({
      template         = string
      send_after_hours = number
    })), [])
  }))
  validation {
    condition     = alltrue(flatten([for k, v in var.follow_up : [for t in v.tasks : t.due_in_hours > 0 && t.due_in_hours <= 8760]]))
    error_message = "Task due_in_hours must be between 0 and 8760 (Genesys workitems are due within 365 days)."
  }
  validation {
    condition     = alltrue(flatten([for k, v in var.follow_up : [for t in v.tasks : length(t.title) >= 3 && length(t.title) <= 256]]))
    error_message = "Task titles must be 3-256 characters (Genesys workitem name limits)."
  }
}

variable "unknown_wrap_up_code" {
  description = "What to do with a wrap-up code the scenario doesn't list. v1 supports ignore."
  type        = string
  default     = "ignore"
  validation {
    condition     = var.unknown_wrap_up_code == "ignore"
    error_message = "Only ignore is supported in v1."
  }
}

# ----------------------------------------------------------------- module options

variable "idempotency_ttl_days" {
  description = "How long wrap-up records are kept to detect duplicate deliveries."
  type        = number
  default     = 7
}

variable "reserved_concurrency" {
  description = "Optional cap on concurrent function runs (protects the Genesys API rate limit). Null = unreserved."
  type        = number
  default     = null
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention for the function (demo default)."
  type        = number
  default     = 7
}
