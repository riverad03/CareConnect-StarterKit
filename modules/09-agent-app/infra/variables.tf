# ----------------------------------------------------------------- deployment

variable "deployment_name" {
  description = "Short lowercase deployment name, used in resource names and SSM paths. Must match modules 12, 01, 06 and 07."
  type        = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,19}$", var.deployment_name))
    error_message = "Use 2-20 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "aws_region" {
  description = "AWS Region for this module's resources (the same as modules 06 and 07)."
  type        = string
}

variable "aws_account_id" {
  description = "Optional guard: the plan fails if your AWS credentials point at a different account."
  type        = string
  default     = null
}

# ----------------------------------------------------------------- Genesys Cloud

variable "genesys_region" {
  description = "Genesys Cloud region (for example us-west-2). Sets the login, API and workspace domains."
  type        = string
}

variable "frontdoor_agent_email" {
  description = "Genesys Cloud user who sees the app (added to the app's group). null: create the group empty and add people in Genesys Cloud."
  type        = string
  default     = null
}

# ----------------------------------------------------------------- other modules (deployed outputs)
variable "widget_queue_id" {
  description = <<-EOT
    Genesys Cloud queue ID whose interactions show the app. Leave null to look up widget_queue in module 01's published
    output (/careconnect/<deployment>/01-front-door/queue_ids), or, without module 01, to use this module's stand-in queue
    (infra/standins.tf). Set it to use a queue you already have.
  EOT
  type        = string
  default     = null
}
variable "transcripts" {
  description = <<-EOT
    Module 06's transcript table (with its KMS key) and insights event bus. Leave null to read module 06's published outputs
    (/careconnect/<deployment>/06-transcription-sentiment/transcript_table_name, transcript_table_arn,
    transcript_kms_key_arn, insights_bus_name), or, without module 06, to use this module's stand-in bus and table
    (infra/standins.tf). Set it to use your own.
  EOT
  type = object({
    table_name  = string
    table_arn   = string
    kms_key_arn = string
    bus_name    = string
  })
  default = null
}
variable "assist" {
  description = <<-EOT
    Module 07's assist table (with its KMS key) and assist event bus. Leave null to read module 07's published outputs
    (/careconnect/<deployment>/07-agent-assist/assist_table_name, assist_table_arn,
    assist_kms_key_arn, assist_bus_name), or, without module 07, to use this module's stand-in bus and table
    (infra/standins.tf). Set it to use your own.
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

variable "app_text" {
  description = "Wording the app shows (scenario pack steps/5-listen-assist.yaml#app)."
  type = object({
    title           = string
    speakers        = map(string)
    automated_label = string
    summary_label   = string
    waiting_text    = string
    sign_in_text    = string
    drafting_text   = string
  })
}

variable "summary_sections" {
  description = "Summary section keys and labels, in display order (scenario pack prompts/agent-assist.yaml)."
  type = list(object({
    key   = string
    label = string
  }))
}

variable "widget_queue" {
  description = "Key of the module 01 queue the app appears on (scenario pack steps/5-listen-assist.yaml#widget_queue)."
  type        = string
}

# ----------------------------------------------------------------- module options

variable "log_retention_days" {
  description = "CloudWatch Logs retention for the functions (demo default)."
  type        = number
  default     = 7
}
