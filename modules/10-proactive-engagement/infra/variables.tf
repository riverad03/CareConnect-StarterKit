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
  description = "AWS Region for this module's resources (the same Region as modules 02 and 08)."
  type        = string
}

variable "aws_account_id" {
  description = "Optional guard: the plan fails if your AWS credentials point at a different account."
  type        = string
  default     = null
}

# ----------------------------------------------------------------- Genesys Cloud

variable "genesys_org_id" {
  description = "Genesys Cloud organization ID. The inbox webhook only accepts requests from this org."
  type        = string
  validation {
    condition     = can(regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", var.genesys_org_id))
    error_message = "Set genesys_org_id to your Genesys Cloud organization ID (a UUID)."
  }
}

variable "genesys_region" {
  description = "Genesys Cloud region (for example us-west-2). The functions call the Platform API there."
  type        = string
}

# ----------------------------------------------------------------- channel and reminders (parameters file)

variable "channels_reminder" {
  description = <<-EOT
    How reminders reach the patient.
      open_messaging (default): an agentless open message, delivered by Genesys Cloud to this
        module's webhook and shown on its demo inbox page. A stand-in for a messaging app.
      voice: an always-running agentless outbound campaign calls and reads the reminder (or leaves
        it as a voicemail). Needs outbound PSTN calling in the org and reminders.caller_id_number.
      sms: an agentless SMS. Needs an SMS number in the org (reminders.sms_from_number).
  EOT
  type        = string
  default     = "open_messaging"
  validation {
    condition     = contains(["open_messaging", "voice", "sms"], var.channels_reminder)
    error_message = "channels_reminder must be open_messaging, voice or sms."
  }
}

variable "reminders_demo_recipient" {
  description = "Demo only: send every reminder to this E.164 number (the presenter's own phone) instead of the patient's."
  type        = string
  default     = null
  validation {
    condition     = var.reminders_demo_recipient == null || can(regex("^\\+[1-9][0-9]{7,14}$", var.reminders_demo_recipient))
    error_message = "reminders_demo_recipient must be E.164, for example +15555550100."
  }
}

variable "reminders_demo_delay_minutes" {
  description = "Demo only: send each reminder this many minutes after wrap-up, instead of the scenario's send_after_hours."
  type        = number
  default     = null
}

variable "reminders_caller_id_number" {
  description = "Voice: an org phone number (E.164) shown as the caller ID."
  type        = string
  default     = null
}

variable "reminders_caller_id_name" {
  description = "Voice: caller name shown with the caller ID."
  type        = string
  default     = "CareConnect Health"
}

variable "reminders_voice_site" {
  description = "Voice: the Genesys Cloud telephony site the campaign dials from."
  type        = string
  default     = "PureCloud Voice - AWS"
}

variable "reminders_sms_from_number" {
  description = "SMS: the org SMS number (E.164) reminders are sent from."
  type        = string
  default     = null
}

# ----------------------------------------------------------------- scenario (from the scenario pack)

variable "templates" {
  description = "Reminder text per template ID; only {first_name} is filled (scenario pack: steps/7-follow-up.yaml#templates)."
  type        = map(string)
}

variable "contact_hours" {
  description = "Daily window reminders are held to (scenario pack: steps/7-follow-up.yaml#contact_hours). Null = any time."
  type = object({
    timezone = string
    start    = string
    end      = string
  })
  default = null
}

# ----------------------------------------------------------------- other modules (deployed outputs)

variable "followup_bus_name" {
  description = "Module 02's follow-up event bus. Null = module 02's output."
  type        = string
  default     = null
}

variable "followup_function_arn" {
  description = "Module 08's follow-up grant function. Null = module 08's output."
  type        = string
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

# ----------------------------------------------------------------- module options

variable "log_retention_days" {
  description = "CloudWatch Logs retention for the functions (demo default)."
  type        = number
  default     = 7
}
