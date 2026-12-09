variable "deployment_name" {
  description = "Short lowercase deployment name, used in resource names and SSM paths. Must match module 12."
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
  description = "Genesys Cloud region of the org (for example us-west-2)."
  type        = string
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
variable "insights_source" {
  description = "Where conversation data comes from: details_jobs (analytics conversation details jobs; built) or lakehouse (Lakehouse data extraction; not built yet)."
  type        = string
  default     = "details_jobs"
  validation {
    condition     = var.insights_source == "details_jobs"
    error_message = "Only details_jobs is built. lakehouse needs the org's Lakehouse data extraction product and is built when it's enabled (see the module design, Section 8)."
  }
}

variable "insights_schedule" {
  description = "EventBridge Scheduler expression for the ingest run."
  type        = string
  default     = "rate(1 hour)"
}

variable "insights_lookback_hours" {
  description = "How many hours back each run fetches (overlap with the previous run)."
  type        = number
  default     = 3
}

variable "insights_curated_retention_days" {
  description = "Days to keep curated conversation rows. The Glue table's partition projection covers the same days, so every kept row is queryable."
  type        = number
  default     = 30
  validation {
    condition     = var.insights_curated_retention_days >= 1 && floor(var.insights_curated_retention_days) == var.insights_curated_retention_days
    error_message = "insights_curated_retention_days must be a whole number of days, at least 1."
  }
}

variable "insights_results_retention_days" {
  description = "Days to keep Athena query results."
  type        = number
  default     = 7
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention for the ingest function (demo default)."
  type        = number
  default     = 7
}
