variable "deployment_name" {
  description = "Short lowercase deployment name, used in resource names and SSM paths. Must match module 08."
  type        = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,19}$", var.deployment_name))
    error_message = "Use 2-20 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "aws_region" {
  description = "AWS Region (the same as module 08)."
  type        = string
}

variable "aws_account_id" {
  description = "Optional guard: the plan fails if your AWS credentials point at a different account."
  type        = string
  default     = null
}

variable "connectors_servicenow_enabled" {
  description = "connectors.servicenow.enabled. The connector deploys only when it's true, so a stray apply can't create it."
  type        = bool
  default     = false
}

variable "connectors_servicenow_credentials_secret_name" {
  description = "An existing Secrets Manager secret holding {instance_url, username, password}. null: this connector creates an empty secret for you to fill in."
  type        = string
  default     = null
}

variable "connectors_servicenow_table" {
  description = "The table cases open in: incident (on every instance) or sn_customerservice_case (needs Customer Service Management)."
  type        = string
  default     = "incident"
  validation {
    condition     = contains(["incident", "sn_customerservice_case"], var.connectors_servicenow_table)
    error_message = "connectors_servicenow_table must be incident or sn_customerservice_case."
  }
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention for the function (demo default)."
  type        = number
  default     = 7
}
