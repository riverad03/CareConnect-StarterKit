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
  description = "AWS Region for this module's resources. Comprehend Medical must be available there."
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
  description = "Genesys Cloud region (for example us-west-2)."
  type        = string
}

variable "transcription_genesys_events" {
  description = "Receive Genesys Cloud transcription events: the EventBridge integration, the partner bus, its rule and the org check. false = AWS-only mode, for trying 06 and 07 with src/transcripts/try_it.py."
  type        = bool
  default     = true
}

variable "check_org_settings" {
  description = "Check at deploy time that the org allows queue-level, low-latency voice transcription (read-only). Needs python3."
  type        = bool
  default     = true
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

# ----------------------------------------------------------------- module options

variable "retention_hours" {
  description = "How long transcripts and insights are kept (DynamoDB TTL)."
  type        = number
  default     = 24
}

variable "min_entity_confidence" {
  description = "Comprehend Medical entities below this confidence are discarded."
  type        = number
  default     = 0.6
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention for the function (demo default)."
  type        = number
  default     = 7
}
