# ----------------------------------------------------------------- deployment

variable "deployment_name" {
  description = "Short lowercase deployment name, used in resource names and SSM paths. Must match modules 12 and 08."
  type        = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,19}$", var.deployment_name))
    error_message = "Use 2-20 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "aws_region" {
  description = "AWS Region for this module's resources (the same as modules 12 and 08). AgentCore Runtime must be available there."
  type        = string
}

variable "aws_account_id" {
  description = "Optional guard: the plan fails if your AWS credentials point at a different account."
  type        = string
  default     = null
}

variable "ai_red_team_entry_points" {
  description = "Let the bridge accept the E10 harness's direct invocations (ai_entry_point.request), which it forwards to the agent's red-team path. Off by default; turn it on in a test deployment before running E10."
  type        = bool
  default     = false
}

variable "adapters_ava_a2a" {
  description = "How the AVA reaches the A2A agent: data_action_bridge (GA path, built: a data action calls this module's bridge, which is the A2A client) or native_a2a (built when Genesys Cloud AVA A2A ships)."
  type        = string
  default     = "data_action_bridge"
  validation {
    condition     = var.adapters_ava_a2a == "data_action_bridge"
    error_message = "Only the GA path (data_action_bridge) is built in v1. native_a2a arrives when Genesys Cloud AVAs can call A2A agents natively."
  }
}

# ----------------------------------------------------------------- scenario (from the scenario pack)

variable "procedures" {
  description = "Procedures the agent can check; id and label are used (steps/3-multi-agent.yaml#procedures)."
  type        = list(object({ id = string, label = string }))
  validation {
    condition     = length(var.procedures) > 0 && alltrue([for p in var.procedures : can(regex("^[a-z][a-z0-9_]{0,39}$", p.id))])
    error_message = "procedures needs at least one entry; IDs are lowercase identifiers (up to 40 characters)."
  }
}

variable "rules" {
  description = "Determination per procedure and plan, with an optional fact that changes it (steps/3-multi-agent.yaml#rules). Fictional, demo only."
  type = map(map(object({
    determination = string
    reason        = string
    unless        = optional(object({ fact = string, determination = string, reason = string }))
  })))
}

variable "default_rule" {
  description = "The determination for a plan without a rule (steps/3-multi-agent.yaml#default_rule)."
  type        = object({ determination = string, reason = string })
}

variable "reasons" {
  description = "What the patient hears for each reason code (steps/3-multi-agent.yaml#reasons)."
  type        = map(string)
  validation {
    # The result's explanation is at most 600 characters (pa_result.schema.json); a longer
    # fixed text would make every check with that reason fail as "unavailable".
    condition     = alltrue([for text in values(var.reasons) : length(text) >= 1 && length(text) <= 600])
    error_message = "Each reason text in steps/3-multi-agent.yaml#reasons must be 1 to 600 characters."
  }
}

variable "agent" {
  description = "The agent's name, description, skill and explanation prompt (steps/3-multi-agent.yaml#agent)."
  type = object({
    name               = string
    description        = string
    skill              = string
    explanation_system = string
  })
}

variable "case" {
  description = "When to offer a benefits case (steps/3-multi-agent.yaml#case); only offer_for is used here."
  type = object({
    offer_for = list(string)
    label     = optional(string, "")
    summary   = optional(string, "")
  })
}

# ----------------------------------------------------------------- other modules' outputs (overrides for a copied module)

variable "ehr_read_function_name" {
  description = "Module 08's read function. Default: module 08's published read_function_name."
  type        = string
  default     = null
}

variable "ehr_write_function_name" {
  description = "Module 08's write function (the bridge records each check there, so a benefits case needs a real one). Default: module 08's published write_function_name."
  type        = string
  default     = null
}

# ----------------------------------------------------------------- module options

variable "log_retention_days" {
  description = "CloudWatch Logs retention for the agent, the bridge and the API (demo default)."
  type        = number
  default     = 7
}
